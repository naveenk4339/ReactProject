"""
STEP 2 - RAG (Retrieval-Augmented Generation).

Fixes step 1: before asking the LLM, we SEARCH our own documents
and give the LLM the relevant facts inside the prompt.

    question -> [retrieve relevant chunks] -> [prompt = chunks + question] -> LLM -> grounded answer

Run:  python step2_rag.py "What is the restocking fee for returns?"
"""

import sys

from llm import call_claude, has_api_key, text_of
from rag import VectorStore, build_rag_prompt, check_citations, cited_sources

question = sys.argv[1] if len(sys.argv) > 1 else "What is AutoMart's restocking fee for returns?"
store = VectorStore()

print(f"QUESTION: {question}\n")

# 1 + 2. Index (done inside VectorStore) and Retrieve
retrieved = store.search(question, top_k=3)
print("RETRIEVED CHUNKS (most similar first):")
for r in retrieved:
    print(f"  score={r['score']}  [{r['source']}]  {r['text']}")

if not retrieved:
    # Nothing relevant: answering anyway would only invite a made-up answer, so skip the LLM call.
    print("  (nothing relevant found)\n\nANSWER: I don't know - none of our documents cover that.")
    sys.exit()

# 3a. Augment the prompt
prompt = build_rag_prompt(question, retrieved)
print("\nPROMPT SENT TO THE LLM:\n" + "-" * 60 + f"\n{prompt}\n" + "-" * 60)

if not has_api_key():
    print("\n(No ANTHROPIC_API_KEY set - stopping before the LLM call.)")
    sys.exit()

# 3b. Generate
answer = text_of(call_claude([{"role": "user", "content": prompt}]))
print("\nLLM ANSWER (grounded in our documents):\n")
print(answer)

# 4. Guardrail: did the LLM actually cite the facts we gave it?
check = check_citations(answer, retrieved)
if check["invalid"]:
    print(f"\nWARNING: cites sources that don't exist: {check['invalid']}")
elif check["missing"]:
    print("\nWARNING: no citations, so this answer can't be checked against our documents.")
else:
    print(f"\n(citations OK: {check['cited']})")

# 5. Show the customer what each [n] refers to, so every claim can be checked
if check["cited"]:
    print("\nSources:")
    for line in cited_sources(retrieved, check["cited"]):
        print("  " + line)
