"""
STEP 3 - AI Agent.

An agent = LLM + TOOLS + a LOOP.
  - We describe some tools (functions) to the LLM.
  - The LLM decides WHICH tool to call and with WHAT inputs.
  - OUR code runs the tool and sends the result back.
  - Repeat until the LLM says it has the final answer.

RAG becomes just one of the agent's tools ("search_policies").

    user question
        |
        v
    +--------+   "call get_car_price(model='Model 3')"   +-------------+
    |  LLM   | ----------------------------------------> |  our code   |
    | (brain)| <---------------------------------------- | runs tool   |
    +--------+            result: 42000                  +-------------+
        |   (loops until no more tool calls)
        v
    final answer

Run:  python step3_agent.py "I want a Model 3 on a 60 month loan, credit score 750. Monthly payment? Can I return it?"
"""

import json
import re
import sys
import time
from datetime import date, datetime, timedelta

from llm import call_claude, has_api_key, text_of
from rag import VectorStore

store = VectorStore()

# ---------------------------------------------------------------
# 1. TOOLS - plain Python functions the agent is allowed to use
# ---------------------------------------------------------------

CAR_PRICES = {"model 3": 42000, "civic": 26000, "camry": 29000, "mustang": 38000}  # pretend database
CAR_STOCK = {"model 3": 4, "civic": 7, "camry": 0, "mustang": 2}  # cars on the lot right now


def search_policies(query):
    """RAG as a tool: look up AutoMart's policy documents.

    When nothing is relevant enough, say so explicitly. A bare [] leaves the LLM
    guessing what to do; a plain note tells it to admit it doesn't know.
    """
    results = store.search(query, top_k=3)
    if not results:
        return {"results": [], "note": "No AutoMart policy covers this. Try other words once; "
                                         "if still nothing, tell the customer you don't know."}
    return {"results": results}


def get_car_price(model):
    """Look up a car price in our 'database'.

    The LLM often adds the brand ("Tesla Model 3", "Honda Civic"), so we also accept
    an input that contains exactly one known model name. If nothing matches, the error
    lists the valid names so the LLM can retry with one of them.
    """
    name = match_model(model)
    if name is None:
        return unknown_model_error(model)
    return {"model": name, "price_usd": CAR_PRICES[name]}


def check_stock(model):
    """How many of a model are on the lot. Stock changes daily, so the LLM must never guess it."""
    name = match_model(model)
    if name is None:
        return unknown_model_error(model)
    count = CAR_STOCK[name]
    return {"model": name, "in_stock": count, "available": count > 0}


BRANDS = {"tesla": "model 3", "honda": "civic", "toyota": "camry", "ford": "mustang"}  # one model per brand here


def match_model(model):
    """Find the known model name in what the LLM sent: trims spaces and accepts a brand
    prefix ("Honda Civic"), other spellings ("Model-3", "model3") and a brand alone
    ("How much is the Tesla?" -> "Tesla"). Returns None unless exactly one known model matches."""
    name = re.sub(r"[-_.,]", " ", model.lower())  # "Model-3" -> "model 3"
    name = re.sub(r"([a-z])(\d)", r"\1 \2", name)    # "model3" -> "model 3"
    name = " ".join(name.split())                   # trim and collapse spaces
    if name in CAR_PRICES:
        return name
    matches = [known for known in CAR_PRICES if f" {known} " in f" {name} "]
    if len(matches) == 1:
        return matches[0]
    # a brand on its own; "Honda Accord" is NOT a Civic, so only an exact brand name counts
    return BRANDS.get(name) if not matches else None


def unknown_model_error(model):
    return {"error": f"Unknown model '{model}'. Available models: {', '.join(sorted(CAR_PRICES))}"}


LOAN_TERMS_MONTHS = (36, 48, 60, 72)  # same terms as knowledge_base/financing.txt


def calculate_monthly_payment(loan_amount, annual_rate_percent, months):
    """Standard loan (EMI) formula. LLMs are bad at exact math - so we give them a calculator."""
    # The LLM chooses these inputs, so check them: a clear error lets it correct itself.
    if loan_amount <= 0:
        return {"error": "loan_amount must be greater than 0"}
    if annual_rate_percent < 0:
        return {"error": "annual_rate_percent cannot be negative"}
    if months <= 0 or months != int(months):
        return {"error": "months must be a whole number greater than 0"}
    if months not in LOAN_TERMS_MONTHS:
        # without this, a 6000-month "loan" got a cheerful $150/month answer
        terms = ", ".join(map(str, LOAN_TERMS_MONTHS))
        return {"error": f"AutoMart offers loan terms of {terms} months only, not {months}"}
    r = annual_rate_percent / 100 / 12
    exact = loan_amount * r * (1 + r) ** months / ((1 + r) ** months - 1) if r else loan_amount / months
    payment = round(exact, 2)
    # "How much interest will I pay in total?" is a common follow-up: do that math here too.
    # Totals come from the exact payment, not the rounded one: 12000 at 0% over 36 months is
    # 36 x 333.33 = 11999.88, which showed -$0.12 "interest". Like a real lender, the last
    # payment absorbs the rounding (333.45 there), so the payments add up to the total.
    total_paid = round(exact * months, 2)
    return {
        "monthly_payment_usd": payment,
        "final_payment_usd": round(total_paid - payment * (months - 1), 2),
        "total_paid_usd": total_paid,
        "total_interest_usd": round(total_paid - loan_amount, 2),
    }


MIN_DOWN_PAYMENT_RATE = 0.10  # same rules as knowledge_base/financing.txt


def get_loan_offer(credit_score, car_price):
    """Rate, minimum down payment and largest loan for a customer, from financing.txt.

    "Score 750, Model 3, minimum down payment" used to leave the LLM to read the rate from
    a search result and work out 10% of the price itself; this does both exactly.
    """
    if not 300 <= credit_score <= 850:
        return {"error": "credit_score must be between 300 and 850"}
    if car_price <= 0:
        return {"error": "car_price must be greater than 0"}
    # "above 700" gets 6.5%; "between 600 and 700" (700 included) gets 9%
    rate = 6.5 if credit_score > 700 else 9.0 if credit_score >= 600 else None
    if rate is None:
        return {"eligible": False,
                "reason": "AutoMart's financing policy lists no rate for credit scores below 600; "
                          "the customer should contact the store"}
    down = round(car_price * MIN_DOWN_PAYMENT_RATE, 2)
    return {
        "eligible": True,
        "annual_rate_percent": rate,
        "min_down_payment_usd": down,
        "max_loan_amount_usd": round(car_price - down, 2),
        "loan_terms_months": list(LOAN_TERMS_MONTHS),
    }


FREE_DELIVERY_MILES = 50  # same numbers as knowledge_base/delivery.txt
COST_PER_EXTRA_MILE = 2


def calculate_delivery_cost(distance_miles):
    """Delivery fee: free within 50 miles of a store, then $2 for every extra mile."""
    if distance_miles < 0:
        return {"error": "distance_miles cannot be negative"}
    extra_miles = max(0, distance_miles - FREE_DELIVERY_MILES)
    return {"distance_miles": distance_miles, "delivery_cost_usd": round(extra_miles * COST_PER_EXTRA_MILE, 2)}


DELIVERY_BUSINESS_DAYS = (3, 5)  # "3 to 5 business days after payment" in delivery.txt


def add_business_days(start, days):
    """Count forward `days` weekdays (Mon-Fri) from `start`, skipping weekends."""
    current = start
    while days > 0:
        current += timedelta(days=1)
        if current.weekday() < 5:
            days -= 1
    return current


def estimate_delivery_dates(payment_date):
    """Earliest and latest delivery date for a payment made on payment_date (YYYY-MM-DD).
    Date math across weekends is easy for code and easy for an LLM to get wrong."""
    try:
        text = payment_date.strip()  # " 2026-10-23 " is still a fine date
        # LLMs sometimes send a timestamp ("2026-10-23T14:30:00Z"); only its date part counts
        paid = datetime.fromisoformat(text).date() if "T" in text else date.fromisoformat(text)
    except (AttributeError, TypeError, ValueError):
        return {"error": f"payment_date must be a date like 2026-10-23, got {payment_date!r}"}
    earliest, latest = (add_business_days(paid, n) for n in DELIVERY_BUSINESS_DAYS)
    return {
        "payment_date": paid.isoformat(),
        "earliest_delivery": f"{earliest.isoformat()} ({earliest:%A})",
        "latest_delivery": f"{latest.isoformat()} ({latest:%A})",
        # delivery.txt: "Customers can also pick up the car from the store on the same day."
        # Without this the LLM only knows about the 3-5 day wait and never offers the faster option.
        "store_pickup": f"{paid.isoformat()} ({paid:%A}), the same day as payment",
    }


RETURN_WINDOW_DAYS = 7  # same rules as knowledge_base/return_policy.txt
RETURN_MAX_MILES = 300
RESTOCKING_FEE_RATE = 0.02


def check_return_eligibility(days_since_delivery, miles_driven, bought_on_clearance, car_price=None):
    """Apply the return policy's rules: within 7 days, under 300 miles, not a clearance car.
    Combining several rules is easy for code and easy for an LLM to get subtly wrong."""
    if days_since_delivery < 0 or miles_driven < 0:
        return {"error": "days_since_delivery and miles_driven cannot be negative"}
    if car_price is not None and car_price <= 0:
        return {"error": "car_price must be greater than 0"}
    reasons = []
    if days_since_delivery > RETURN_WINDOW_DAYS:
        reasons.append(f"more than {RETURN_WINDOW_DAYS} days since delivery")
    if miles_driven >= RETURN_MAX_MILES:
        reasons.append(f"driven {RETURN_MAX_MILES} miles or more")
    if bought_on_clearance:
        reasons.append("clearance cars cannot be returned")
    result = {"eligible": not reasons, "reasons": reasons}
    if not reasons and car_price is not None:
        result["restocking_fee_usd"] = round(car_price * RESTOCKING_FEE_RATE, 2)
    return result


NEW_WARRANTY_DAYS, NEW_WARRANTY_MILES = 3 * 365, 36000  # same rules as knowledge_base/warranty.txt
USED_WARRANTY_DAYS = 90
WARRANTY_EXCLUSIONS = ["tires", "brake pads", "wiper blades", "damage from accidents"]


def check_warranty(new_car, days_since_purchase, miles_driven):
    """Is the car still under warranty? New: 3 years or 36,000 miles, whichever comes first
    (bumper-to-bumper). Used: 90 days, engine and transmission only. "Whichever comes first"
    is a two-condition rule that is easy for code and easy for an LLM to get wrong."""
    if days_since_purchase < 0 or miles_driven < 0:
        return {"error": "days_since_purchase and miles_driven cannot be negative"}
    if new_car:
        days_left = NEW_WARRANTY_DAYS - days_since_purchase
        miles_left = NEW_WARRANTY_MILES - miles_driven
        result = {"covered": days_left > 0 and miles_left > 0, "coverage": "bumper-to-bumper"}
        if result["covered"]:
            result.update(days_left=days_left, miles_left=miles_left)
        else:
            result["ended_because"] = "time limit (3 years) reached" if days_left <= 0 else "36,000 mile limit reached"
    else:
        days_left = USED_WARRANTY_DAYS - days_since_purchase
        result = {"covered": days_left > 0, "coverage": "powertrain (engine and transmission)"}
        if result["covered"]:
            result["days_left"] = days_left
        else:
            result["ended_because"] = "90 day limit reached"
    result["not_covered"] = WARRANTY_EXCLUSIONS
    return result


TOOL_FUNCTIONS = {
    "search_policies": search_policies,
    "get_car_price": get_car_price,
    "calculate_monthly_payment": calculate_monthly_payment,
    "get_loan_offer": get_loan_offer,
    "calculate_delivery_cost": calculate_delivery_cost,
    "check_stock": check_stock,
    "estimate_delivery_dates": estimate_delivery_dates,
    "check_return_eligibility": check_return_eligibility,
    "check_warranty": check_warranty,
}

# ---------------------------------------------------------------
# 2. TOOL DESCRIPTIONS - what the LLM reads to decide what to call
# ---------------------------------------------------------------

TOOLS = [
    {
        "name": "search_policies",
        "description": "Search AutoMart's policy documents (returns, warranty, financing/interest rates, delivery).",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "What to look for"}},
            "required": ["query"],
        },
    },
    {
        "name": "get_car_price",
        "description": "Get the price in USD of a car model sold by AutoMart.",
        "input_schema": {
            "type": "object",
            "properties": {"model": {"type": "string", "description": "e.g. 'Model 3', 'Civic'"}},
            "required": ["model"],
        },
    },
    {
        "name": "check_stock",
        "description": "Check how many cars of a model AutoMart has in stock right now.",
        "input_schema": {
            "type": "object",
            "properties": {"model": {"type": "string", "description": "e.g. 'Model 3', 'Civic'"}},
            "required": ["model"],
        },
    },
    {
        "name": "calculate_monthly_payment",
        "description": "Calculate the monthly loan payment, the last payment (it absorbs cent rounding), and the total paid and total interest over the loan.",
        "input_schema": {
            "type": "object",
            "properties": {
                "loan_amount": {"type": "number"},
                "annual_rate_percent": {"type": "number"},
                "months": {"type": "integer", "enum": list(LOAN_TERMS_MONTHS),
                           "description": "Loan term; AutoMart offers 36, 48, 60 or 72 months"},
            },
            "required": ["loan_amount", "annual_rate_percent", "months"],
        },
    },
    {
        "name": "get_loan_offer",
        "description": "Get the customer's loan offer from AutoMart's financing policy: interest rate for their "
                       "credit score, minimum down payment, largest loan amount and the available terms.",
        "input_schema": {
            "type": "object",
            "properties": {
                "credit_score": {"type": "integer", "description": "300 to 850"},
                "car_price": {"type": "number", "description": "In USD, e.g. from get_car_price"},
            },
            "required": ["credit_score", "car_price"],
        },
    },
    {
        "name": "calculate_delivery_cost",
        "description": "Calculate the home delivery fee in USD for a distance in miles from the nearest AutoMart store.",
        "input_schema": {
            "type": "object",
            "properties": {"distance_miles": {"type": "number", "description": "Miles from the nearest store"}},
            "required": ["distance_miles"],
        },
    },
    {
        "name": "estimate_delivery_dates",
        "description": "Estimate the earliest and latest home delivery date (3 to 5 business days, weekends skipped) "
                       "for a payment made on a given date, plus the same-day store pickup option.",
        "input_schema": {
            "type": "object",
            "properties": {"payment_date": {"type": "string", "description": "Payment date as YYYY-MM-DD"}},
            "required": ["payment_date"],
        },
    },
    {
        "name": "check_return_eligibility",
        "description": "Check whether a customer can return a car under AutoMart's return policy, "
                       "and the restocking fee if they can (give car_price to get the fee).",
        "input_schema": {
            "type": "object",
            "properties": {
                "days_since_delivery": {"type": "integer"},
                "miles_driven": {"type": "number"},
                "bought_on_clearance": {"type": "boolean"},
                "car_price": {"type": "number", "description": "Optional, in USD, to compute the restocking fee"},
            },
            "required": ["days_since_delivery", "miles_driven", "bought_on_clearance"],
        },
    },
    {
        "name": "check_warranty",
        "description": "Check whether a car is still under AutoMart's warranty (new: 3 years or 36,000 miles, "
                       "whichever comes first; used: 90 days powertrain), what it covers and what is left.",
        "input_schema": {
            "type": "object",
            "properties": {
                "new_car": {"type": "boolean", "description": "true if bought new, false if used"},
                "days_since_purchase": {"type": "integer"},
                "miles_driven": {"type": "number", "description": "Miles driven since purchase"},
            },
            "required": ["new_car", "days_since_purchase", "miles_driven"],
        },
    }
]

SYSTEM_PROMPT = (
    "You are AutoMart's car-shop assistant. Use the tools to look up facts and do math. "
    "Never guess prices, rates or policies - always check with a tool. Keep the final answer short."
)


def system_prompt(today=None):
    """SYSTEM_PROMPT plus today's date. LLMs don't know the current date, so without this
    "if I pay today, when does my car arrive?" would make it guess estimate_delivery_dates' input."""
    today = today or date.today()
    return f"{SYSTEM_PROMPT} Today's date is {today.isoformat()} ({today:%A})."

# ---------------------------------------------------------------
# 3. THE AGENT LOOP
# ---------------------------------------------------------------


JSON_TYPES = {"string": str, "number": (int, float), "integer": int, "boolean": bool}


def input_problems(name, tool_input):
    """Check the LLM's tool input against that tool's input_schema in TOOLS.

    LLMs sometimes send "120" instead of 120, or forget a field. Without this check the
    tool crashes with "'<' not supported between instances of 'str' and 'int'", which
    doesn't tell the LLM what to fix. Returns a list of plain-English problems ([] = OK).
    """
    schema = next(t["input_schema"] for t in TOOLS if t["name"] == name)
    props = schema["properties"]
    problems = [f"missing required input '{key}'" for key in schema.get("required", []) if key not in tool_input]
    for key, value in tool_input.items():
        if key not in props:
            problems.append(f"unknown input '{key}' (expected: {', '.join(props)})")
            continue
        expected = props[key]["type"]
        # in Python True is also an int, so a boolean is never accepted as a number
        if not isinstance(value, JSON_TYPES[expected]) or (isinstance(value, bool) and expected != "boolean"):
            problems.append(f"'{key}' must be a {expected}, got {type(value).__name__} {value!r}")
    return problems


def run_tool(name, tool_input):
    """Run one tool the LLM asked for. Returns (result, is_error).

    is_error=True tells the LLM the call failed so it can fix its input and retry.
    That covers four cases: an unknown tool name, input that doesn't match the tool's
    schema, a tool that raised an exception, and a tool that returned {"error": ...}
    (bad input, unknown car model, ...).
    """
    if name not in TOOL_FUNCTIONS:
        return f"Unknown tool '{name}'. Available tools: {', '.join(TOOL_FUNCTIONS)}", True
    problems = input_problems(name, tool_input)
    if problems:
        return f"Invalid input for {name}: " + "; ".join(problems), True
    try:
        result = TOOL_FUNCTIONS[name](**tool_input)
    except Exception as e:
        return f"Tool failed: {type(e).__name__}: {e}", True
    return result, isinstance(result, dict) and "error" in result


def summarize_trace(trace):
    """Turn a run_agent trace into the numbers you'd put on a dashboard:
    how many tool calls, how many failed, which tools, the slowest one, total tool time."""
    slowest = max(trace, key=lambda t: t["ms"], default=None)
    return {
        "tool_calls": len(trace),
        "errors": sum(t["is_error"] for t in trace),
        "cache_hits": sum(t.get("cached", False) for t in trace),
        "steps": max((t["step"] for t in trace), default=0),
        "tools_used": sorted({t["tool"] for t in trace}),
        "slowest_tool": slowest and {"tool": slowest["tool"], "ms": slowest["ms"]},
        "total_tool_ms": round(sum(t["ms"] for t in trace), 2),
    }


def run_agent(question, messages=None, max_steps=10, trace=None):
    """messages = the conversation so far. Pass the same list again to keep memory (see step4_chat.py).

    trace = optional list; every tool call is appended to it as a dict (step, tool, input,
    result, is_error, ms, cached). This is "tracing": in production you'd send it to a log or
    observability tool to see why an agent answered the way it did and where time went.
    """
    if messages is None:
        messages = []
    messages.append({"role": "user", "content": question})
    # LLMs often repeat an identical call (price lookup again after a stock check). Our tools
    # are pure lookups/calculations, so reuse the first answer: in production that saves
    # real API/database calls and latency. One cache per question, so data is never stale.
    cache = {}

    for step in range(1, max_steps + 1):
        response = call_claude(messages, system=system_prompt(), tools=TOOLS)
        messages.append({"role": "assistant", "content": response.content})

        # No tool requested -> the LLM has its final answer
        if response.stop_reason != "tool_use":
            return text_of(response)

        # Run every tool the LLM asked for, then send all results back together
        tool_results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            print(f"[step {step}] LLM calls {block.name}({json.dumps(block.input)})")
            started = time.perf_counter()
            key = (block.name, json.dumps(block.input, sort_keys=True))
            cached = key in cache
            if not cached:
                cache[key] = run_tool(block.name, block.input)
            result, is_error = cache[key]
            if trace is not None:
                trace.append({
                    "step": step,
                    "tool": block.name,
                    "input": block.input,
                    "result": result,
                    "is_error": is_error,
                    "ms": round((time.perf_counter() - started) * 1000, 2),
                    "cached": cached,
                })
            print(f"         result -> {json.dumps(result)}")
            tool_results.append({
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": json.dumps(result),
                "is_error": is_error,
            })
        messages.append({"role": "user", "content": tool_results})

    return "Stopped: too many steps."


if __name__ == "__main__":
    question = sys.argv[1] if len(sys.argv) > 1 else (
        "I want to buy a Model 3 with a 60 month loan and my credit score is 750. "
        "What will my monthly payment be after the minimum down payment, and can I return it if I don't like it?"
    )
    print(f"QUESTION: {question}\n")

    if not has_api_key():
        print("(No ANTHROPIC_API_KEY set - the LLM 'brain' is unavailable, but here are the tools working on their own:)\n")
        print("search_policies('interest rate credit score') ->", search_policies("interest rate credit score"))
        print("get_car_price('Model 3') ->", get_car_price("Model 3"))
        print("check_stock('Toyota Camry') ->", check_stock("Toyota Camry"))
        print("get_loan_offer(750, 42000) ->", get_loan_offer(750, 42000))
        print("calculate_monthly_payment(37800, 6.5, 60) ->", calculate_monthly_payment(37800, 6.5, 60))
        print("calculate_delivery_cost(80) ->", calculate_delivery_cost(80))
        print("estimate_delivery_dates('2026-10-23') ->", estimate_delivery_dates("2026-10-23"))
        print("check_return_eligibility(5, 120, False, 42000) ->", check_return_eligibility(5, 120, False, 42000))
        print("check_warranty(True, 400, 38000) ->", check_warranty(True, 400, 38000))
        print("\nWith a key, the LLM decides by itself which of these to call and in what order.")
        sys.exit()

    trace = []
    print("\nFINAL ANSWER:\n" + run_agent(question, trace=trace))
    print("\nTRACE SUMMARY:", json.dumps(summarize_trace(trace)))
