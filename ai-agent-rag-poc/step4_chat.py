"""
STEP 4 - Chat with memory.

LLMs are STATELESS: every API call starts from zero and remembers nothing.
"Memory" is just us sending the whole conversation again on every call.

    turn 1:  [user: "Price of a Civic?"]                                   -> LLM
    turn 2:  [user: "Price of a Civic?", assistant: "$26,000",
              user: "And the monthly payment over 48 months?"]             -> LLM
                                                    ^ "it" = the Civic, because the LLM sees turn 1 again

So the follow-up "what about 72 months?" works without repeating the car or the credit score.
Trade-off: the history grows every turn (more tokens = more cost), so real apps trim or
summarize old turns once the conversation gets long.

Run:  python step4_chat.py      (type 'quit' to exit)
"""

from llm import has_api_key
from step3_agent import run_agent

MAX_TURNS = 10  # questions the assistant remembers; older ones are dropped to cap token cost


def trim_history(messages, max_turns=MAX_TURNS):
    """Keep only the last max_turns questions and everything after them.

    A "turn" starts at a user message whose content is plain text (the question).
    We only ever cut right before such a message, never between an assistant's
    tool call and the user message carrying its tool result: the API rejects a
    conversation whose tool result has lost its tool call.
    """
    starts = [i for i, m in enumerate(messages) if m["role"] == "user" and isinstance(m["content"], str)]
    if len(starts) <= max_turns:
        return messages
    return messages[starts[-max_turns]:]


def ask(question, history):
    """One chat turn. If the call fails (refusal, reply cut off, network error), undo the turn.

    run_agent appends the question (and any tool calls) to history as it goes. Left there after
    a failure, a half-finished turn breaks every later request: the API rejects a tool call with
    no result, and two user messages in a row. So we roll history back and let the chat go on.
    """
    history[:] = trim_history(history, MAX_TURNS - 1)  # leave room for this question
    before = len(history)
    try:
        return run_agent(question, messages=history)
    except Exception as e:  # noqa: BLE001 - any failure ends this turn, not the whole chat
        del history[before:]
        return f"Sorry, that didn't work ({e}). Please try again."


if __name__ == "__main__":
    if not has_api_key():
        print("(No ANTHROPIC_API_KEY set - chat needs the LLM. Try:  python -m unittest test_poc.py -v")
        print(" test_chat_memory_keeps_history shows how memory works without a key.)")
        raise SystemExit

    history = []  # <- this list IS the agent's memory
    print("AutoMart assistant. Ask anything, then a follow-up like 'what about 72 months?'. Type 'quit' to exit.\n")
    while True:
        question = input("You: ").strip()
        if question.lower() in {"quit", "exit", ""}:
            break
        answer = ask(question, history)
        print(f"\nAssistant: {answer}")
        print(f"(memory: {len(history)} messages will be sent with your next question)\n")
