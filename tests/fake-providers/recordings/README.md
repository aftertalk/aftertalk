# Recordings

Provider answers replayed by the fake providers, one JSON file per request,
named after its kind and key (see `../app.py`). `../record.py` fills this folder from
the real providers. The files are committed; a prompt change changes the
chat keys, so record again after changing a prompt.

Each file holds `kind` (`transcription`, `chat` or `diarization`), `model`,
`status`, `content_type` and `body`, the provider's answer as it came.

The files are public and hold transcripts. Record only the synthetic or
consented calls in `samples/`, never a real customer call.
