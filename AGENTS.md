# Passdown

The code of Passdown, the ai-assets MCP server. Only code, tests and docs belong here.

- Never put anyone's records, names, contact details or home-folder paths in this repository, not in tests or examples either: make examples up. The records are in a separate private repository (`~/ai-assets`, or the folder in `AI_ASSETS_DIR`).
- `server.py` is one file, Python 3.9+, standard library only.
- A record is never rewritten. A change to the format must keep every old record readable.
- Test: `python3 -m unittest`. The tests use temporary folders and never touch a real library.
