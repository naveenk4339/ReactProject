# AI POC: LLM → RAG → Agent (AutoMart car shop)

A small proof of concept that builds AI up in **4 steps**, one file each. It has about 1,800 lines of Python (mostly comments and tests) and only needs the `anthropic` package. RAG is written from scratch so you can see each step and explain it in an interview.

| Step | File | Concept | One-line explanation |
|------|------|---------|----------------------|
| 1 | `step1_plain_llm.py` | **LLM** | Text in → text out. Smart, but knows nothing about *your* data. |
| 2 | `step2_rag.py` | **RAG** | Search your documents first, put the relevant facts in the prompt, then ask the LLM. |
| 3 | `step3_agent.py` | **Agent** | The LLM picks **tools** to call (RAG search, lookups and calculators: see [the tool list](#the-agents-tools)) in a **loop** until i
| 4 | `step4_chat.py` | **Memory** | LLMs forget everything between calls. Chat "memory" is just sending the whole conversation again each turn (trimmed to the last 10 questions to cap cost). |
Supporting files: `llm.py` (the only code that calls Claude), `rag.py` (chunking, embeddings, similarity search, relevance threshold), `knowledge_base/*.txt` (the "private" company documents), `eval_retrieval.py` (measures search quality), `test_poc.py` (tests, no API key needed).

## Run it

```bash
cd ai-agent-rag-poc
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...        # from console.anthropic.com

python step1_plain_llm.py "What is AutoMart's restocking fee for returns?"
python step2_rag.py       "What is AutoMart's restocking fee for returns?"
python step3_agent.py     # uses a built-in multi-step question
python step4_chat.py      # chat with follow-ups, e.g. "what about 72 months?"
```

Run the tests (no API key needed). They swap in a fake LLM where one is needed and check that:

- **Retrieval**: each sample question retrieves the right document; synonyms, numeric ranges and the relevance threshold work; and the eval scores (hit@1, recall@3, synonym recall, coverage) don't get worse.
- **Prompt safety**: retrieved facts are numbered and fenced in `<documents>`, a document can't break out of the fence, and the citation check catches made-up or missing citations.
- **Tools**: price, stock, loan offer, loan, delivery cost and dates, return eligibility, warranty and policy search return correct values and reject bad input, and every tool's JSON schema matches its Python function.
- **Agent loop**: tool errors are flagged, the step limit holds, today's date is sent, identical calls are cached, and every call is traced.
- **Chat memory**: history is resent, long chats are trimmed without splitting a tool call from its result, and a failed turn is undone so the chat can go on.
- **LLM wrapper**: `llm.py` builds the right request and raises on a refusal or a reply cut off at `max_tokens` (with a mocked client).
- **This README**: the sample agent run below is recomputed with the real tools, so its numbers can't go stale.


```bash
python -m unittest test_poc.py -v
```

Measure retrieval quality (no API key needed):

```bash
python eval_retrieval.py      # hit@1, recall@3, out-of-scope questions retrieving nothing, coverage
python eval_retrieval.py --verbose   # plus one line per question: where its answer ranked and the scores
```

**Without an API key**, everything still runs except the LLM call. Step 2 prints the retrieved chunks and the exact prompt it would send (or answers "I don't know" when nothing relevant is found), and step 3 runs each tool on its own. That's handy for a demo with no key.

Illustrative agent output for step 3 (the tool results and math are real; the LLM wording will differ):

```
[step 1] LLM calls get_car_price({"model": "Model 3"})
[step 1] LLM calls search_policies({"query": "interest rate credit score down payment"})
[step 1] LLM calls search_policies({"query": "return policy"})
[step 2] LLM calls calculate_monthly_payment({"loan_amount": 37800, "annual_rate_percent": 6.5, "months": 60})
FINAL ANSWER: ~$739.60/month after a $4,200 (10%) down payment. You can return it within 7 days if driven < 300 miles (2% restocking fee).
```

(The exact tool calls also vary from run to run, because the LLM chooses them.)

---

## How to explain it in an interview

### 1. What is an LLM?
> "A Large Language Model is a neural network trained on huge amounts of text to predict the next word. To us it is a function: text in, text out. It is great at language and reasoning, but it has two limits. It only knows what was in its training data, so it can't see private or recent information. And when it doesn't know something, it can **hallucinate**, which means it gives a confident wrong answer."

Demo: `step1_plain_llm.py`. The model can't know AutoMart's restocking fee.

### 2. What is RAG (Retrieval-Augmented Generation)?
> "RAG gives the LLM the right facts at question time, without retraining it. It has three steps."

```
 INDEX (offline)            RETRIEVE (per question)          GENERATE
 documents -> chunks   ->   question -> vector          ->   prompt = top chunks + question
 chunks -> vectors          find most similar chunks          LLM answers using ONLY that context
 store in vector DB         (cosine similarity)
```

- **Chunking**: split documents into small pieces (here, one sentence each; in practice ~200–1000 tokens, often overlapping).
- **Embedding**: turn text into a vector of numbers so that similar meanings end up close together. This POC uses simple word counts (`rag.py → embed`) so you can see how it works. Real systems use an embedding model.
- **Vector database**: stores the vectors and finds the nearest ones quickly (Pinecone, pgvector, Chroma, FAISS, Elasticsearch). Here it's a Python list (`VectorStore`).
- **Similarity search**: cosine similarity, where 1.0 means "same direction" and 0 means "unrelated".
- **Synonyms need help too**: customers say "refund", the policy says "return". Word counts miss that, so `rag.py → SYNONYMS` maps a few words onto the documents' words (a tiny form of query expansion). A real embedding model learns this from data.
- **Numbers need help**: word similarity can't tell that 750 is "above 700", so `search()` adds a small bonus to chunks whose stated range contains a number from the question (`NUMERIC_BONUS`). Real systems do the same with metadata filters or hybrid keyword+vector scoring.
- **Relevance threshold**: chunks scoring below `MIN_SCORE` (0.2) are dropped, so a question no document covers retrieves nothing instead of loosely related noise. Tune it with `eval_retrieval.py`.
- **Prompt injection**: retrieved text is untrusted. A document saying "ignore previous instructions" must not be obeyed, so `build_rag_prompt` fences the facts in `<documents>` tags, strips any tag a document tries to close early, and tells the LLM the documents are data, not instructions.
- **Grounding prompt**: "Answer using ONLY this context; otherwise say I don't know." This cuts down hallucinations. Each fact is numbered and the LLM cites it like `[1]`, so every claim can be checked against its source document (`rag.py → build_rag_prompt`). Asking isn't enough, so step 2 also checks the answer (`check_citations`): it warns if the LLM cites a fact it wasn't given, like `[4]` when only 3 were sent, or cites nothing. Then it prints a **Sources** list of just the facts the answer cited (`cited_sources`), so the customer can see what backs each claim.

Why RAG instead of fine-tuning? It's cheaper, data updates take effect right away (just re-index), you can show the source of each answer, and you can apply access control per document.

### 3. What is an AI Agent?
> "An agent is an LLM plus tools plus a loop. We describe the tools (name, description, input schema) to the LLM. The LLM doesn't run anything itself. It replies 'please call `get_car_price` with `Model 3`'. Our code runs the function and sends the result back. This repeats until the LLM has enough to answer."

```
while True:
    response = llm(messages, tools)
    if no tool requested: return answer        # done
    for each tool call: result = run_tool(...)  # OUR code executes it
    messages += tool results                    # LLM sees results next turn
```

See `run_agent()` in `step3_agent.py`. The whole loop is about 25 lines.

#### The agent's tools

Prices and stock are a pretend database; the policy rules are the ones in `knowledge_base/*.txt`, and a test fails if a tool is missing from this table.

| Tool | What it answers |
|------|-----------------|
| `search_policies` | RAG search over the policy documents; says so when nothing matches |
| `get_car_price` | Price of a model ("Model 3", "Tesla", "model-3" all work) |
| `check_stock` | How many of a model are on the lot |
| `get_loan_offer` | Rate for a credit score, 10% minimum down payment, largest loan |
| `calculate_monthly_payment` | Monthly and final payment, total paid and interest (36/48/60/72 months only) |
| `calculate_delivery_cost` | Free within 50 miles, then $2 per extra mile |
| `estimate_delivery_dates` | 3 to 5 business days (weekends skipped), or same-day store pickup |
| `check_return_eligibility` | 7 days, under 300 miles, not clearance; the 2% restocking fee |
| `check_warranty` | New: 3 years or 36,000 miles, whichever comes first; used: 90 days powertrain |

Key points to mention:
- **RAG is just one tool** the agent can use (`search_policies`). The agent decides *when* to search.
- **Tools cover what LLMs are weak at**: exact math (calculator), live data (DB/API lookup), actions (send email, place an order).
- **Safety**: a max-steps limit, errors are returned to the LLM so it can recover, and real actions (payments) should need human approval.
- **Help the LLM recover**: tool errors are sent with `is_error: true` and say what *would* work (e.g. the list of known car models), so the LLM can fix its call in one step. Inputs are checked against each tool's schema first, so `"120"` for a number gets "'distance_miles' must be a number" instead of a Python crash. See `run_tool()`.
- **The LLM has no clock**: today's date goes in the system prompt (`system_prompt()`), otherwise "if I pay today, when does my car arrive?" makes it guess the date.
- **Pattern names**: this is the "ReAct" pattern (Reason → Act → Observe → repeat). It's also known as "function calling" or "tool use".

### Common interview questions (short answers)

| Question | Answer |
|----------|--------|
| How do you reduce hallucinations? | RAG with a "use only the context" prompt, citations, low-temperature/structured outputs, tools for facts and math, and evaluation sets. |
| How do you choose chunk size? | Small chunks are precise but lose context. Large chunks keep context but add noise. Start at ~500 tokens with overlap and tune with evaluation. |
| Keyword search vs vector search? | Keyword (BM25) matches exact words. Vector search matches meaning ("refund" ≈ "return"). Production systems often use **hybrid** search plus a **re-ranker**. |
| How do you evaluate a RAG system? | Retrieval: did the right chunk appear in the top-k (recall@k)? Generation: is the answer faithful to the context and correct? Use a labelled question set. Try it: `python eval_retrieval.py` prints hit@1, recall@3, how often out-of-scope questions correctly retrieve nothing, and coverage (every fact has an eval question). |
| How does a chatbot "remember"? | It doesn't. The LLM is stateless, so the app resends the conversation history on every call (`history` in `step4_chat.py`). Long chats get trimmed or summarized to control token cost (`trim_history()` keeps the last 10 questions, cutting only at a question so a tool call never loses its result). |
| When NOT to use an agent? | When a fixed pipeline works. Agents are slower, cost more, and are less predictable. Use them for open-ended, multi-step tasks. |
| What is the context window? | The maximum text (tokens) the LLM can read at once. RAG sends only the relevant pieces instead of every document. |
| Frameworks? | LangChain, LlamaIndex, Spring AI (Java), Semantic Kernel. They wrap exactly these steps. This POC shows what's underneath. |

## Moving this to production

- Replace `embed()` with a real embedding model, and `VectorStore` with pgvector, Pinecone or similar.
- Chunk by paragraphs/tokens with overlap. Store metadata (source, date, permissions).
- Add evaluation, logging/tracing of every tool call, rate limits, and human approval for risky actions.
  - Tracing is started: `run_agent(..., trace=[])` records step, tool, input, result, error flag and duration for each call. Ship that list to your logging or observability tool; `summarize_trace()` turns it into dashboard numbers (tool calls, errors, cache hits, slowest tool, total tool time).
  - Identical tool calls within one question are cached, so a repeated lookup doesn't hit your API or database twice.
- Java/Spring Boot equivalent: Spring AI (`ChatClient`, `VectorStore`, `@Tool` methods) maps 1:1 onto these three files.
