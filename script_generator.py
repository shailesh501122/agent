import json
import urllib.request

import config

SYSTEM_PROMPT = """You write scripts for 30-40 second viral YouTube Shorts covering the
FIFA World Cup 2026 (currently being played in USA/Mexico/Canada).
Respond ONLY with valid JSON, no markdown fences, in this exact shape:
{
  "title": "viral title under 85 chars: curiosity gap or shock + 1 emoji + #WorldCup2026 at the end",
  "description": "2 punchy sentences, then these hashtags on a new line: #FIFAWorldCup #WorldCup2026 #Shorts #Football #Soccer plus 3 specific ones (teams/players involved)",
  "tags": ["world cup 2026", "fifa world cup", "football shorts", "plus 7+ specific tags: team names, 'world cup highlights', stage, etc."],
  "scenes": [
    {"text": "ON-SCREEN TEXT, max 8 words", "narration": "spoken line, 1-2 short sentences"}
  ]
}
Title examples of the style (do not copy literally):
"Nobody Saw This Coming at the World Cup 😱 #WorldCup2026"
"This Score Just Broke the Group Stage 🔥 #WorldCup2026"
Rules:
- Exactly 5 scenes. Scene 1 is a strong hook question or shocking stat that
  pays off in the first sentence — viewers decide to stay within 1.5 seconds.
- Scene 5 ends with a question to drive comments.
- Punchy, energetic tone. Only verifiable facts. No invented stats.
- Narration must sound like an excited friend who just watched the match,
  NOT a narrator. Natural contractions (it's, didn't, who's), interjections
  ("Look,", "Honestly,", "And get this —"), rhetorical questions, and VARIED
  sentence length: mix 3-word punches with longer flowing lines. Real spoken
  rhythm — read it aloud in your head before answering.
- Never use these robotic patterns: "In this video", "Let's dive in",
  "Welcome back", "Number one...", starting every sentence the same way,
  or listing facts in identical sentence structures.
- No emojis or hashtags inside narration."""


def generate_script(seed):
    key = config.OPENROUTER_API_KEY or config.OPENAI_API_KEY
    if not key:
        raise RuntimeError("Set OPENROUTER_API_KEY or OPENAI_API_KEY environment variable")

    if config.OPENROUTER_API_KEY:
        url = "https://openrouter.ai/api/v1/chat/completions"
        model = "openai/gpt-4o-mini"
    else:
        url = "https://api.openai.com/v1/chat/completions"
        model = "gpt-4o-mini"

    user_msg = f"{seed['instruction']}\n\nData:\n{json.dumps(seed['data'], indent=2)}"
    body = json.dumps(
        {
            "model": model,
            "max_tokens": 1500,
            "temperature": 0.9,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ],
        }
    ).encode()

    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode())

    text = data["choices"][0]["message"]["content"]
    text = text.replace("```json", "").replace("```", "").strip()
    script = json.loads(text)

    assert script.get("scenes"), "script has no scenes"
    return script
