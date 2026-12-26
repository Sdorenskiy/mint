# MINT: offline pilot quick start (Linux)

**Prerequisites:** Linux x86_64, CPython 3.11, an authorised corporate gateway and a trusted local single-user instance. Debian 12 is the reference test environment, not Astra certification. Python and compatible system libraries must already be available; installing the bundled Python packages does not require administrator access.

For the optional agent pilot, first install approved corporate OpenCode, connect Expert using internal instructions and run `pwd`, `opencode --version`, `opencode mcp list` in the approved project. Check expert-system is connected and test an authorised read. Confirm read-only GitLab access with the administrator before using it. Native MINT needs neither agent nor Expert.

1. From a successful **main** run for the approved version in [offline-pilot-wheels](https://github.com/Sdorenskiy/mint/actions/workflows/offline-pilot.yml), download the `mint-offline-pilot-linux-x86_64-py311.zip` artifact, not the source ZIP. Transfer it via an authorised channel. Check `PILOT-BUILD.txt` for version, commit and target when present.
2. For a new installation, adjust the example download path as necessary, then run:

   ```bash
   python3 --version
   uname -m
   mkdir "$HOME/mint-pilot" &&
   python3 -m zipfile -e "$HOME/Downloads/mint-offline-pilot-linux-x86_64-py311.zip" "$HOME/mint-pilot" &&
   cd "$HOME/mint-pilot/mint-main" &&
   bash install.sh wheels &&
   .venv/bin/python check_install.py --local-only
   ```

   Expect Python 3.11.x, x86_64 and a successful local check. Stop on error; do not use internet pip or unpack over an installed MINT.
   If authorised, stop indexing and transfer a complete trusted snapshot including manifest.json, indexes and sources to a new private directory. Verify integrity, permissions, index and embedding model compatibility first. Pickled data can execute code. Never copy credentials or personal profiles. Use the same absolute directory in KB_DIR and the mint server's --kb-dir.

3. Edit the generated `.env` using approved gateway and model settings (`LLM_API_URL`, `LLM_MODEL`, `LLM_API_KEY`, `EMBED_API_URL`, `EMBED_MODEL`, optional reranker, trusted `CA_BUNDLE_PATH`, `KB_DIR`). Never disable TLS or copy someone else's credentials. Run `chmod 600 .env`, then `.venv/bin/python check_install.py` if internal service calls (including an LLM test) are authorised.
4. If using OpenCode, follow the organisation's installation instructions. In the verified existing OpenCode project run `pwd`, `opencode --version`, `opencode mcp list`. Confirm the intended Wiki and permissions. If missing, have the pilot owner configure the approved Wiki MCP following [MCP.md](MCP.md) and [OPENCODE.md](OPENCODE.md); do not replace the corporate profile or duplicate a server name. Add to MINT's `.env`, replacing the example with the actual verified project directory:

   ```dotenv
   MINT_OPENCODE_UI=1
   MINT_OPENCODE_CWD=/absolute/path/to/verified/opencode/project
   ```

   Omit these settings if using only MINT. The project directory is not the KB path.
   Have the operator use the installed .venv/bin/python from the MINT root with `-m mint.wiki_mcp --kb-dir /absolute/path/to/kb`. Check `opencode mcp list` in the approved project and `.venv/bin/python check_install.py --opencode` in MINT. The pilot expects mint and expert-system connected. Verify alternative names, partial results and actual access independently.

5. From MINT run `bash run_mint.sh --server.address 127.0.0.1`, open http://127.0.0.1:8501 and check the sidebar version. Index approved documents if necessary. Test native MINT, then OpenCode with the Wiki list, audit, document generation and chat. Check actual Wiki evidence, not just the configured path. Keep confidential material and raw events local. Stop with Ctrl+C.
6. To update, stop MINT, back up the installation and any external KB, then run from the **existing installation**:

   ```bash
   cd "$HOME/mint-pilot/mint-main" &&
   bash update.sh "$HOME/Downloads/mint-offline-pilot-linux-x86_64-py311.zip" &&
   .venv/bin/python check_install.py --local-only &&
   bash run_mint.sh --server.address 127.0.0.1
   ```

   Verify version and MCP connection. Existing settings and data are kept. Linux update.sh from 21.4.73 snapshots managed paths and the virtual environment before mutation (allow free disk space for a second copy). It restores them on copy/install failures. Power loss, SIGKILL, incomplete restoration or changes to a separate Neo4j service are not transactional; do not start MINT or delete a remaining .mint-update-backup until the operator verifies recovery. The first upgrade using an older updater still needs a separate backup. The Linux updater copies only known distribution files, not opencode.json/opencode.jsonc, .streamlit/secrets.toml, local eval questions or arbitrary files. Shipped .streamlit/config.toml is updated. Extract to a separate folder; linked archive members, links in updated files and external/hard-linked venv files (except normal Python interpreter symlinks) are rejected before mutation. Use trusted packages; the updater does not sandbox install.sh. For an older updater (e.g. 21.4.54), verify the extracted bundle first as described in [INSTALL.md](INSTALL.md).

See [full installation and troubleshooting](INSTALL.md).

In the OpenCode workspaces (Consultant, Audit, Documents), starting new work requires confirmation. Cancel keeps the results in session memory. Download any required files and revisions before reloading the page, closing the app or confirming a reset; documents are not automatically saved to disk. A MINT reset does not delete the OpenCode session.


## Pilot acceptance on a colleague's workstation

Use approved test material. Record actual outcomes, not simply absence of exceptions.

| Check | Expected result |
| --- | --- |
| Launch | Local verification succeeds, loopback UI opens, version matches PILOT-BUILD.txt. |
| Wiki/MCP | Intended database, document count and fingerprint when available; configured status alone is not evidence of a call. |
| Native Consultant | Known question answered with correct sources. |
| OpenCode Consultant | Same question, then contextual follow-up; saving/loading the two-part prompt preserves its text. |
| OpenCode Audit | Small document reviewed, specific supported findings and contextual follow-up. |
| OpenCode Documents | Word without a mandatory template; open/download; clarification does not change Word, revision creates a new version. |
| Cancellation/reset | Running state visible; no automatic retry; heed unconfirmed cancellation warning; downloaded files survive reset. |
| Diagnostics | Download after completion; inspect before sharing, no raw events without approval. |
| Update | New version, retained settings and database; repeat one control question. |

Feedback: MINT version, OS/Python, scenario and executor; expected/actual result, duration, reproducibility, severity (blocking/workaround/suggestion). For quality, record missed or distorted requirements and specialist assessment. Share only approved redacted diagnostics, not confidential texts, names or paths. Automated tests do not establish answer quality; actual corporate acceptance and support arrangements remain separate. Defer expanded graph and audit features until pilot feedback.
