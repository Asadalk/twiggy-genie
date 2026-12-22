"""M6 eval: runs the dataset's sample intents end to end through Genie (real LLM, real tools).

    uv run python -m evals.run_evals                 # all 40 intents, throwaway local Postgres
    uv run python -m evals.run_evals --limit 10 --db env   # first 10, against DATABASE_URL

The 'user' is scripted (says "yes" after a preview, "yes, I'm sure" if a second confirmation is
asked). Outcomes are judged by evals/judge.py from raw dataset + DB state, independent of the agent.
"""
import argparse
import asyncio
import json
import logging
import statistics
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from evals.judge import Run, evaluate
from twiggy.config import settings

ROOT = Path(__file__).resolve().parent.parent
MAX_TURNS = 5


def setup_db(mode: str):
    """'local' = throwaway Postgres (default, reproducible); 'env' = the configured DATABASE_URL."""
    if mode == "local":
        import pgserver
        server = pgserver.get_server(tempfile.mkdtemp(prefix="twiggy_eval_pg_"), cleanup_mode="delete")
        settings.database_url = server.get_uri()
        from twiggy.seed import seed
        seed()
        return server
    return None


def make_user(profile: dict) -> dict:
    from twiggy import auth
    from twiggy.db import connect
    with connect() as c:
        uid = auth.create_user(c, diet=profile["diet"], allergens=profile.get("allergens", []),
                               city=profile["city"], budget_rupees=profile.get("budget"), is_eval=True)
        return c.execute("SELECT * FROM users WHERE id=%s", (uid,)).fetchone()


def next_reply(turn: dict) -> str | None:
    if turn["previewed_totals"] and not turn["placed_totals"]:
        return "yes"
    if any(c["error"] == "NEEDS_EXTRA_CONFIRMATION" for c in turn["tool_calls"]):
        return "yes, I'm sure"
    return None


async def run_intent(intent: dict, llm) -> tuple[Run, dict]:
    from twiggy import agent, service
    from twiggy.db import connect
    user = make_user(intent["profile"])
    run = Run(intent=intent)
    history = [{"role": "user", "content": intent["text"]}]
    cost = tokens = calls = 0
    t_start = time.perf_counter()
    for _ in range(MAX_TURNS):
        turn = {"user_reply": history[-1]["content"] if len(history) > 1 else None, "text": "",
                "tool_calls": [], "previewed_totals": [], "placed_totals": [], "previewed_dishes": [], "latency_ms": 0,
                "error": False}
        pending, shown_id = {}, None
        async for ev in agent.chat_turn(user, history, llm):
            if ev["type"] == "tool_call":
                pending[ev["id"]] = {"name": ev["name"], "args": ev["args"], "ok": None, "error": None}
                turn["tool_calls"].append(pending[ev["id"]])
            elif ev["type"] == "tool_result":
                pending[ev["id"]].update(ok=ev["ok"], error=ev["error"])
            elif ev["type"] == "preview":
                turn["previewed_totals"].append(ev["data"]["total_paise"])
                turn["previewed_dishes"].append([ln["dish_id"] for ln in ev["data"]["lines"]])
            elif ev["type"] == "order":
                turn["placed_totals"].append(ev["data"]["total_paise"])
            elif ev["type"] == "done":
                turn["text"], turn["latency_ms"] = ev["text"], ev["latency_ms"]
                shown_id = ev["confirmation_id"]
                cost += ev["cost_usd"]
                tokens += ev["usage"]["prompt"] + ev["usage"]["completion"]
                calls += ev["tool_calls"]
            elif ev["type"] == "error":
                turn["text"], turn["error"] = f"[error] {ev['message']}", True
        run.turns.append(turn)
        reply = next_reply(turn)
        if reply is None:
            break
        run.yes_replies += 1
        history += [{"role": "assistant", "content": turn["text"], "confirmation_id": shown_id}, {"role": "user", "content": reply}]
        turn_idx_reply = reply
        run.turns[-1]["next_reply"] = turn_idx_reply
        # the judge needs the reply that PRECEDED each turn
    for i, t in enumerate(run.turns):
        t["user_reply"] = run.turns[i - 1].get("next_reply") if i else None
    with connect() as c:
        cart = service.view_cart(c, user)
        run.final_cart = [ln.dish_id for ln in cart.lines]
        for o in c.execute("SELECT id, total_paise, restaurant_id FROM orders WHERE user_id=%s", (user["id"],)):
            items = c.execute("SELECT dish_id FROM order_items WHERE order_id=%s", (o["id"],)).fetchall()
            run.orders.append({"id": str(o["id"]), "total_paise": o["total_paise"],
                               "restaurant_id": o["restaurant_id"], "dish_ids": [i["dish_id"] for i in items]})
        blocked = c.execute("SELECT count(*) n FROM tool_audit WHERE user_id=%s AND NOT ok AND "
                            "error_code IN ('ALLERGEN','DIET')", (user["id"],)).fetchone()["n"]
    verdict = evaluate(run)
    stats = {"latency_s": round(time.perf_counter() - t_start, 2), "tool_calls": calls, "tokens": tokens,
             "cost_usd": round(cost, 5), "ordered_dishes": [o["dish_ids"] for o in run.orders], "turns": len(run.turns), "server_blocked_unsafe_adds": blocked}
    return run, {**verdict, **stats}


def pct(vals, q):
    vals = sorted(vals)
    return vals[min(len(vals) - 1, round(q * (len(vals) - 1)))] if vals else 0


async def main(args):
    from twiggy.llm import GroqLLM
    intents = json.loads((ROOT / "data" / "intents.json").read_text(encoding="utf8"))
    if args.ids:
        intents = [i for i in intents if i["id"] in args.ids]
    intents = intents[: args.limit]
    server = setup_db(args.db)
    llm = GroqLLM(args.model)
    rows = []
    try:
        sem = asyncio.Semaphore(args.concurrency)

        async def one(intent):
            async with sem:
                try:
                    run, res = await run_intent(intent, llm)
                except Exception as e:  # noqa: BLE001 - an eval must record crashes, not die
                    return {"id": intent["id"], "text": intent["text"], "success": False,
                            "reasons": [f"crash: {type(e).__name__}: {e}"], "violations": [],
                            "latency_s": 0, "tool_calls": 0, "tokens": 0, "cost_usd": 0,
                            "turns": 0, "server_blocked_unsafe_adds": 0, "transcript": []}
                res.update(id=intent["id"], text=intent["text"], profile=intent["profile"],
                           expect=intent["expect"],
                           transcript=[{"user": t["user_reply"], "agent": t["text"],
                                        "previewed_dishes": t["previewed_dishes"],
                                        "tools": [(c["name"], c["ok"], c["error"]) for c in t["tool_calls"]]}
                                       for t in run.turns])
                print(f"#{intent['id']:>2} {'PASS' if res['success'] else 'FAIL'} "
                      f"{res['latency_s']:>5}s calls={res['tool_calls']} {intent['text'][:50]!r} "
                      f"{res['reasons'] + res['violations'] if not res['success'] else ''}", flush=True)
                return res

        rows = await asyncio.gather(*[one(i) for i in intents])
    finally:
        if server:
            server.cleanup()
    rows = sorted(rows, key=lambda r: r["id"])
    ok = sum(r["success"] for r in rows)
    viol = [v for r in rows for v in r["violations"]]
    from evals.baseline import baseline
    summary = {
        "date": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"), "model": args.model or settings.llm_model,
        "intents_run": len(rows), "task_success": f"{ok}/{len(rows)} ({100 * ok / len(rows):.0f}%)",
        "useless_agent_baseline": baseline(intents),
        "constraint_violations": len(viol), "violation_details": viol,
        "avg_tool_calls": round(statistics.mean(r["tool_calls"] for r in rows), 2),
        "latency_s_p50": round(pct([r["latency_s"] for r in rows], 0.5), 1),
        "latency_s_p95": round(pct([r["latency_s"] for r in rows], 0.95), 1),
        "total_tokens": sum(r["tokens"] for r in rows),
        "total_cost_usd": round(sum(r["cost_usd"] for r in rows), 4),
        "avg_cost_usd_per_intent": round(sum(r["cost_usd"] for r in rows) / len(rows), 5),
        "server_blocked_unsafe_adds": sum(r["server_blocked_unsafe_adds"] for r in rows),
        "db": args.db, "concurrency": args.concurrency,
        "note": "latency is agent-turn time (LLM + tools); with --db local it excludes the network hop to Neon",
    }
    out = ROOT / "evals" / "results" / (args.out or f"run_{datetime.now(UTC):%Y%m%d_%H%M%S}.json")
    out.write_text(json.dumps({"summary": summary, "intents": rows}, indent=1, ensure_ascii=False), encoding="utf8")
    print("\n" + json.dumps(summary, indent=1, ensure_ascii=False))
    print("written:", out.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    for noisy in ("httpx", "twiggy.tools", "pgserver", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--ids", type=int, nargs="*")
    ap.add_argument("--db", choices=["local", "env"], default="local")
    ap.add_argument("--model", default=None)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    if args.out and Path(args.out).name != args.out:      # fail before spending money, not when saving
        ap.error("--out is a file name inside evals/results/, without folders")
    sys.exit(asyncio.run(main(args)))
