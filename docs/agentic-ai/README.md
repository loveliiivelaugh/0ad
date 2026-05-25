# Agentic AI Workstream

This folder captures the local work done to turn this 0 A.D. source checkout
into a live, Mac-native, agent-controlled RTS runtime.

Documents:

- `CHECKPOINT_REPORT.md`
  - concise current-state checkpoint, outcomes, and next steps
- `PROJECT_REPORT.md`
  - holistic narrative from source checkout to live headless ally bot
- `DEVELOPER_HANDOFF.md`
  - practical onboarding guide for the next developer picking this up

Key code areas:

- `source/tools/rlclient/python/zero_ad/cli.py`
- `source/tools/rlclient/python/zero_ad/world_state.py`
- `source/tools/rlclient/python/zero_ad/memory.py`
- `source/tools/rlclient/python/zero_ad/brain.py`
- `source/tools/rlclient/python/zero_ad/supervisor.py`
- `libraries/osx/build-osx-libs.sh`
- `libraries/source/spidermonkey/patch.sh`

Key local runtime artifacts:

- `binaries/system/pyrogenesis`
- `source/tools/rlclient/python/.venv`
- `.local-cmake`
- `.local-bin/pkg-config`
