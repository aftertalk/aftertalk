"""Run the fake providers in record mode (item 80a).

Every request without a recording is sent to the real provider and the answer is saved in `recordings/`. Point the
speech, language-model and diarization connections at http://<this host>:8000/v1 with any key, process the sample
calls, then commit the new files.

The real keys come from your environment and never leave this process for anything but the provider:

    FAKE_UPSTREAM_SPEECH_URL    FAKE_UPSTREAM_SPEECH_KEY     an OpenAI-compatible speech API, e.g. https://api.openai.com/v1
    FAKE_UPSTREAM_LLM_URL       FAKE_UPSTREAM_LLM_KEY        an OpenAI-compatible chat API
    FAKE_UPSTREAM_PYANNOTE_KEY  (FAKE_UPSTREAM_PYANNOTE_URL, default https://api.pyannote.ai/v1)

    pip install -r tests/fake-providers/requirements.txt
    python tests/fake-providers/record.py [--port 8000]
"""

import argparse
import os
import sys
from pathlib import Path

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    missing = [n for n in ("SPEECH", "LLM", "PYANNOTE") if not os.environ.get(f"FAKE_UPSTREAM_{n}_KEY")]
    if missing:
        print("No key for: " + ", ".join(missing) + ". Those requests will fail.", file=sys.stderr)
    os.environ["FAKE_RECORD"] = "1"
    sys.path.insert(0, str(Path(__file__).parent))
    uvicorn.run("app:app", host=args.host, port=args.port, access_log=False)


if __name__ == "__main__":
    main()
