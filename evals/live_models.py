"""Validate configured model providers with synthetic delivery requests."""
import argparse
import asyncio
import json
import time

from backend import llm
from backend.agent import private_prompt
from backend.config import get_settings

CASES = (
    ("Deliver tomorrow morning", "en", "reattempt"),
    ("Kal subah delivery karo", "hinglish", "reattempt"),
    ("कल सुबह डिलीवरी करें", "hi", "reattempt"),
    ("நாளை காலை டெலிவரி செய்ய", "ta", "reattempt"),
    ("Please pay online", "en", "prepaid"),
)


async def validate(provider, delay_seconds=0):
    settings = get_settings()
    if not getattr(settings, provider + "_api_key"):
        raise ValueError("Provider credentials are missing")
    other = "groq" if provider == "gemini" else "gemini"
    setattr(settings, other + "_api_key", "")
    results = []
    for index, (text, language, intent) in enumerate(CASES):
        if index and delay_seconds:
            await asyncio.sleep(delay_seconds)
        # Each request uses the normal masking and schema validation path.
        safe, _ = private_prompt(text)
        started = time.monotonic()
        try:
            result = await llm.extract(safe, {})
            results.append({"language": language, "provider": result.usage.get("provider"),
                            "detected_language": result.detected_language, "intent": result.intent,
                            "input_tokens": result.usage.get("input_tokens"),
                            "output_tokens": result.usage.get("output_tokens"),
                            "passed": result.detected_language == language and result.intent == intent
                            and result.usage.get("provider") == provider,
                            "elapsed_ms": round((time.monotonic() - started) * 1000),
                            "estimated_inr": result.usage.get("estimated_inr")})
        except ValueError:
            results.append({"language": language, "provider": provider, "passed": False,
                            "error": "Provider unavailable or response invalid"})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("gemini", "groq"), required=True)
    parser.add_argument("--execute-live", action="store_true", help="Send synthetic requests to the provider")
    parser.add_argument("--delay-seconds", type=float, default=0, help="Pause between requests to respect quotas")
    args = parser.parse_args()
    if not args.execute_live:
        parser.error("--execute-live is required")
    if args.delay_seconds < 0:
        parser.error("--delay-seconds must be nonnegative")
    try:
        results = asyncio.run(validate(args.provider, args.delay_seconds))
    except ValueError as error:
        raise SystemExit(str(error)) from None
    print(json.dumps(results, indent=2))
    if not all(row["passed"] for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
