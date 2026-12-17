"""Terminal chat against a RUNNING server (the real customer experience).

    python scripts/chat_cli.py                       # new conversation
    python scripts/chat_cli.py --conversation <id>   # resume a saved one
    python scripts/chat_cli.py --url http://127.0.0.1:8000 --user test-user-1

Type Egyptian Arabic. Commands: /confirm  /edit  /cancel  /list  exit
Reads AI_SERVICE_API_KEY from your .env automatically.
"""

import argparse

import httpx
from dotenv import dotenv_values


def show(data: dict) -> None:
    print(f"\nالبوت: {data['reply']}")

    for chip in data.get("suggestedReplies") or []:
        print(f"   [اقتراح] {chip}")

    summary = data.get("requestSummary")
    if summary:
        print("\n  ┌───────── ملخص الطلب ─────────")
        print(f"  │ التصنيف : {summary['categoryName']}")
        print(f"  │ الخدمة  : {summary['serviceName']}")
        print(f"  │ المشكلة : {summary['problem']}")
        print(f"  │ العنوان : {summary['address']}")
        if summary.get("quantityLabel"):
            print(f"  │ الكمية  : {summary['quantityLabel']}")
        if summary.get("complexityLabel"):
            print(f"  │ الصعوبة : {summary['complexityLabel']}")
        print(f"  │ التكلفة : {summary['priceLabel'] or 'تتحدد بعد المعاينة'}"
              f"  ({summary['confidenceLabel'] or '-'})")
        for note in summary["notes"]:
            print(f"  │  • {note}")
        if summary["actions"]:
            print("  │ الأزرار : " + "  |  ".join(
                f"/{a['id']} = {a['label']}" for a in summary["actions"]))
        print("  └──────────────────────────────")

    if data.get("confirmRequested"):
        print("  >>> confirmRequested=true (الـ Backend هو اللي هيأكد ويسجل الطلب)")

    print(f"  status={data['status']}  missing={data['missingFields']}"
          f"  emitReadyEvent={data['emitReadyEvent']}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--user", default="cli-user")
    parser.add_argument("--conversation")
    args = parser.parse_args()

    key = dotenv_values(".env").get("AI_SERVICE_API_KEY")
    if not key:
        raise SystemExit("AI_SERVICE_API_KEY not found in .env")

    headers = {"x-api-key": key}

    with httpx.Client(timeout=90, base_url=args.url, headers=headers) as client:

        def call(path, body):
            resp = client.post(path, json=body)
            if resp.status_code != 200:
                print(f"[{resp.status_code}] {resp.text}")
                return None
            return resp.json()

        first = call("/chat/start", {"userId": args.user,
                                     "conversationId": args.conversation})
        if first is None:
            return
        conversation_id = first["conversationId"]
        print(f"(conversationId = {conversation_id})")
        show(first)

        while True:
            text = input("\nأنت: ").strip()

            if text.lower() in {"exit", "quit", "خروج"}:
                print(f"للاستكمال لاحقًا: --conversation {conversation_id}")
                break
            if not text:
                continue

            if text == "/list":
                resp = client.get("/conversations", params={"userId": args.user})
                for c in resp.json().get("conversations", []):
                    print(f"  {c['conversationId']}  {c['status']}  {c['serviceName']}")
                continue

            if text in {"/confirm", "/edit", "/cancel"}:
                body = {"action": text[1:]}
            else:
                body = {"message": text}

            data = call("/chat", {**body, "userId": args.user,
                                  "conversationId": conversation_id})
            if data:
                show(data)


if __name__ == "__main__":
    main()
