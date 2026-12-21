"""A review's closing lines are kept out of the saved review, and previews are not offered."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "fetch-agent"))

import protocols  # noqa: E402


def check(name, cond, detail=""):
    assert cond, f"FAIL {name}: {detail}"
    print("PASS", name)


body, full = protocols.split_ending("Verdict: ok.\n\n<<<ending>>>\nAsk me anything about this review.")
check("ending marker splits the review from the closing lines",
      body == "Verdict: ok." and full.endswith("Ask me anything about this review.") and "<<<" not in full, (body, full))
body, full = protocols.split_ending("Verdict: ok.\nWhat works: x.\n\nAsk me anything about this review.\nYou can also ask me to export this chat.")
check("without a marker the closing lines are still cut from the saved review",
      body == "Verdict: ok.\nWhat works: x." and "export this chat" in full, (body, full))
check("a reply with no closing lines is kept whole", protocols.split_ending("Verdict: fine.") == ("Verdict: fine.", "Verdict: fine."))

prompts = protocols.SYSTEM_PROMPT + protocols.REVIEW_PROMPT + protocols.REVIEW_ENDING + protocols.CHAT_PROMPT
check("no preview action or offer in the prompts",
      "make_preview" not in prompts and "preview of this screen" not in prompts, prompts)
check("the model is told it can't make images", "can't create or edit images" in protocols.SYSTEM_PROMPT)

print("\nAll ending checks passed.")
