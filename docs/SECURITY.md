# Security

**English** · [Русский — черновик для согласования с ИБ](ru/SECURITY.md)

This page describes what MINT sends where, what it stores, and the known risks — useful for anyone installing
it in an organisation. To report a vulnerability, please use GitHub's
[private vulnerability reporting](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability)
for this repository instead of a public issue.

## Data flows

```
Browser ──HTTP, localhost──► MINT (Python, Streamlit) ──HTTPS──► your model endpoints
                                   │                             (LLM, embeddings, reranker)
                                   └── local files: knowledge base, logs, feedback
```

### Scope of checks

Native mode contacts configured model APIs, including model discovery on page load. Requests uses environment proxies and follows redirects. Check local egress policy. Use the verified Wheels bundle for offline setup. Ordinary installs and updates can contact pip indexes.

Optional OpenCode runs as the current user. Selecting it can run opencode mcp list and start MCP servers. Prompts use stdin. The agent and its Wiki, Expert, GitLab or other servers have their own connections, permissions and session storage. Temporary files and downloads can contain documents. The prompt library lives in ~/.mint/prompt-library. Optional Neo4j uses its configured URI.

The Python network test covers native mode with a mock gateway. UI preview blocks and reports non-local HTTP requests in tested scenarios. Check the real browser, agent and server processes separately in the deployment environment.

- Native mode
  - Streamlit usage statistics are disabled (`.streamlit/config.toml`: `gatherUsageStats = false`).
  - The interface fonts are files in `static/fonts/`, served by
    Streamlit itself (`enableStaticServing = true`, only the `static/` folder is served, at `app/static/`).
  - Documents are accepted as .docx, .pdf (text layer), .md and .txt. Parsing uses no neural models and
    downloads nothing: .docx is read by Docling's Word backend, .pdf by pdfplumber.
- **Incoming connections:** none by default. The page listens on `localhost:8501` only
  (`server.address = "localhost"`), so other computers cannot reach it.
- **What is sent to the models:** fragments of documents from the knowledge base and of the document under
  review (the consultant sends more: whole sections and system cards, up to 60,000 characters per request by
  default, `consult_context_max_chars`), user questions (in the consultant — also the earlier turns of the
  conversation), and review comments. If your documents contain personal or otherwise protected data,
  the model endpoint must be approved for it.

## What is stored where

| Location | Contents | Contains document text |
|---|---|---|
| `KB_DIR` (default `~/knowledge_base`) | document fragments (`parent_store.json`), vectors (FAISS), BM25 index, metadata, the original uploaded .docx files (`sources/`), extracted abbreviations | yes |
| `LOG_DIR` | `mint_system.log` — time, severity and location. MINT_VERBOSE_LOG=1 enables details including query fragments. Existing files remain. | if enabled |
| `LOG_DIR/feedback.jsonl` | 👍/👎 ratings with the question (the consultant request), answer, sources and comment | yes |
| `LOG_DIR/eval/` | quality checks: questions with verbatim phrases from the documents, reports, chat answers | yes |
| `LOG_DIR/audits/` | Opt-in native review history. Reports, logs, findings and metadata may contain document text. Word copies and raw responses are separate options. Delete via Saved reviews. | yes |
| `LOG_DIR/mint_stacks.txt` | a snapshot of the threads on `kill -USR1` (Linux, macOS), if MINT hangs: program file names, line numbers and functions | no |
| `.env` in the program folder | API addresses and the **API key** | no |
| `prompts.yaml` in the program folder (`PROMPTS_PATH`) | your edits of the model prompts saved on the "📝 Prompts" page | no |
| `checklists.yaml` in the program folder (`MINT_CHECKLISTS`) | your review checklists saved on the review tab | no |
| process memory | chat history and the consultant conversation (with the fragments found), results of the current session; gone when the tab is closed or MINT restarts | yes |

The assessment file for improving MINT ("📤 Download the assessment", "📥 Download the assessments") is downloaded
by the user. With texts (the default) it has the findings with quotes from the document; with "Without finding
texts" — only check kinds, severity, marks and reasons, no texts, quotes, sections, comments or file names.

Recommendations:

- **Permissions.** Only the account that runs MINT should have access to `KB_DIR`, `LOG_DIR` and `.env`
  (`chmod 700` on the folders, `chmod 600` on `.env`).
- **Prompt edits.** Anyone who can open MINT can save a prompt edit for everyone ("📝 Prompts" → Save). The
  prompt version and the list of edited prompts are recorded with ratings, review logs and quality checks. On a
  shared server, make `prompts.yaml` read-only for the MINT account if edits should go through an
  administrator: the page then reports that saving failed, and "Try in this session" still works.
- **Pickle files.** The knowledge base files `*.pkl` are loaded with Python's pickle. Never let others write
  into that folder, and never load a knowledge base from an untrusted source.
- **Backups.** Back up `KB_DIR` according to the rules for documents of that category.

## Secrets

- The API key lives in `.env`, which is excluded from the repository by `.gitignore`.
- MINT does not write keys to its log. The self-check `check_install.py` only reports whether a key is set.
- TLS verification is on:
  - a corporate CA is set with `CA_BUNDLE_PATH`;
  - on Windows the system certificate store is used;
  - `SSL_INSECURE=1` disables verification. It is meant only for debugging in an internal network, and MINT
    logs a warning when it is set.

## Dependencies

| Package | Purpose | License |
|---|---|---|
| Streamlit | web interface | Apache 2.0 |
| Docling (slim build `docling-slim`, .docx reader only: no PyTorch, no models) | .docx parsing | MIT |
| pdfplumber (with pdfminer.six and pypdfium2) | .pdf parsing from the text layer, without models; no network access | MIT; pypdfium2: Apache 2.0 / BSD-3 |
| faiss-cpu | vector search | MIT |
| NumPy | numerics | BSD |
| requests | HTTPS calls to the APIs | Apache 2.0 |
| python-docx | reading and writing .docx | MIT |
| python-dotenv | reading `.env` | BSD |
| PyYAML | reading model prompts (`mint/prompts/*.yaml`) and `config.yaml` | MIT |
| truststore | OS certificate store | MIT |

Pin exact versions with `requirements.lock` (see [INSTALL.md](INSTALL.md#pinning-versions-for-maintainers)).

## Known risks and limitations

- **No authentication or access control.** This is fine locally, because the page is reachable only from the
  user's own computer. For a shared server, see below.
- **One knowledge base per instance.** All users of one instance share its knowledge base. Documents under
  review, chat history and reports are per session and kept in memory.
- **Instructions inside documents** (prompt injection). Document text can influence the model's output.
  Results are advisory, and source links let users verify them.
- **Model errors.** The model can miss an issue or be wrong. MINT supports expert review; it does not replace
  it.

## Checking in a sandbox

What to hand over, what to expect, and how to go through every function without a model gateway. The behaviour
in the table below is confirmed by `tests/test_network.py`. It records everything MINT does outside through
Python's own event log (audit hooks, PEP 578), so the actions of the libraries are visible too, not only MINT's
code. The scenarios cover native workflows: knowledge base, chat, consultant, a saved review, fix verification and
the whole page on a real Streamlit server with a browser session. The test runs on GitHub on every change and
every night (Ubuntu, Debian 12, Windows) and prints a summary table. You can run it in the sandbox as well:
`.venv/bin/python tests/test_network.py` (Windows: `.venv\Scripts\python tests\test_network.py`).

**What to hand over:**

- the release archive from the Releases page (Source code, .zip or .tar.gz) and its checksum:
  `sha256sum mint-<version>.zip` (Windows: `certutil -hashfile mint-<version>.zip SHA256`);
- the offline bundle, the `wheels` folder ([INSTALL → Offline bundle](INSTALL.md#offline-bundle)). With it the
  installation needs no internet: `./install.sh wheels` (Windows: `install.bat wheels`). Exact package versions
  are in `requirements.lock`.

**What to expect:**

| What | MINT's behaviour |
|---|---|
| Rights | An ordinary user account, no administrator |
| Installation | `install.sh` / `install.bat` create `.venv` in the program folder and install the packages into it from the offline bundle or an internal mirror (pip). Nothing is installed into the system: no services, autostart, scheduled tasks or registry changes. To remove MINT, delete the program folder, `KB_DIR` and `LOG_DIR` |
| Processes | Native mode without agent uses one Python process: `python -m streamlit run app.py`. MINT starts no other programs. Two known starts: `run_mint.sh` / `run_mint.bat` open the browser once at start (`xdg-open`, `open` or `start`); on Linux and macOS the Docling library runs `uname -p` once at the first .docx parsing — Python's standard `platform.processor()`, the processor type for Docling's version info |
| Incoming connections | `localhost:8501` only |
| Outgoing connections | Native mode with mock gateway, excluding OpenCode and Neo4j. Check proxies and redirects separately. |
| File writes | `KB_DIR`, `LOG_DIR` and the OS temporary folder. Into the program folder only during installation (`.venv`, `.env` from the template), on a user action (`prompts.yaml`, `checklists.yaml`) and Python's byte-code cache (`__pycache__`) |
| Signals | Registers a `SIGUSR1` handler (Linux, macOS): `kill -USR1` writes a snapshot of the threads to `LOG_DIR/mint_stacks.txt`. MINT sends no signals itself |

**Going through every function without a model gateway.** A sandbox usually has no gateway. The gateway
imitation answers with canned replies and listens on 127.0.0.1 only:

```bash
.venv/bin/python tests/mock_server.py 8099     # Windows: .venv\Scripts\python tests\mock_server.py 8099
```

It prints the lines for `.env`. Put them there, start `./run_mint.sh` (`run_mint.bat`) and go through: upload a
.docx to the base → a chat question → the consultant → a review → fix verification. The answers are canned:
this checks the program's behaviour, not the quality of answers.

## Running on a shared server

| Measure | How |
|---|---|
| Isolation | A dedicated VM or container (`Dockerfile`) and a service account without administrator rights |
| Access | A reverse proxy (nginx etc.) with your organisation's authentication (SSO/LDAP) and TLS. MINT listens only on `127.0.0.1` behind the proxy |
| Network | Outgoing traffic only to the model endpoints; incoming only from the proxy |
| Streamlit | Set `server.address = "127.0.0.1"`, `server.fileWatcherType = "none"`, and `server.maxUploadSize` as needed. XSRF protection is on by default (`server.enableXsrfProtection`) |
| Data | Only the service account can access `KB_DIR`, `LOG_DIR` and `.env`. Back up the knowledge base and rotate the logs |
| Separate bases | If documents of different departments must not be mixed, run one instance per department, each with its own `KB_DIR` |

### Trusted Wiki transfer

Knowledge base → Wiki transfer writes an unencrypted ZIP containing indexed originals and indexes under ~/.mint/wiki-transfer. Use matching installations. Transfer SHA-256 independently through an authenticated channel. Only accept trusted senders. Import checks the digest before opening the ZIP, matches the embedding profile, validates inventory and file hashes without loading binary indexes, then publishes to a new directory. Keep space for a temporary copy and extraction. Switch KB_DIR manually, restart and verify MCP separately. Remove temporary archives according to local policy.

### Readiness and model origins

Settings → MINT readiness shows origins, TLS, proxy variable names, model discovery, Wiki manifest and optional OpenCode availability. Explicit MCP checks can start servers. A listing does not verify tool permissions or network routing.

Optional example for the environment or .env after restart
`MINT_MODEL_ORIGINS=https://gateway.example.internal,https://vectors.example.internal:8443`.
List scheme, host and port for every native LLM, embeddings and rerank API without paths or secrets. A nonempty list disables automatic redirects and enforces origins for these clients. Empty keeps existing behavior. DNS, proxies, OpenCode, MCP, Neo4j, browser, setup and upgrades are outside this check. Keep network-level controls.
