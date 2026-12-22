# Concepts → where they live in our code

Chapters from the AI System Design guide (amitshekhariitbhu/ai-system-design), and how each shows up in Twiggy, or why it doesn't.

| Concept | One-line meaning | In Twiggy |
|---|---|---|
| **LLM as the brain** | The model plans and decides the next step; code executes | Any MCP client, or Genie (`app/genie/agent.py`) |
| **Tool calling** | The model *requests* a call with typed arguments; the app runs it | 9 tools; schemas from `app/models.py`; the model never touches the DB |
| **MCP** | A standard plug between assistants and tools | `/mcp`, stateless Streamable HTTP, bearer per user (`app/mcp_server.py`) |
| **Structured output** | Schema-constrained data instead of free text | `*Output` models as `outputSchema`; `strict: true` tools in Genie |
| **Loop vs graph engineering** | The model decides the flow vs code decides the flow | Hybrid: the model picks dishes and when to ask; code owns confirm, limits and the clarify cap (D24, D34) |
| **Guardrails** | Checks the model can't talk its way past | `app/guardrails.py` + services re-checks + the confirmation id |
| **Prompt injection** | Data that tries to become instructions | 8 injected descriptions; quarantine + "no text changes state" (D14) |
| **Memory** | What the agent remembers between turns | `messages` table (D23); preference memory from past orders (G2) |
| **Streaming** | Send tokens and events as they happen | SSE (D25), short streams that reopen on serverless |
| **Rate limiting** | Cap requests and cost | Per-IP on the eval token (`RATE_LIMIT_PER_MIN`, in-memory per serverless instance: a documented trade-off); per-user + daily spend cap on Genie (D22) |
| **Caching** | Reuse work | Prompt caching of system prompt + tools; nothing else needed |
| **Evaluation pipeline** | Measure behaviour statistically, since outputs vary | `evals/run.py`, 40 intents; code checks + Haiku judge (D27–D28) |
| **Observability** | Trace each step: latency, tokens, cost | Per-turn usage in `messages.usage`; tool trace via SSE (to be designed) |
| **Fault tolerance** | Timeouts, retries, fallbacks | To be designed before Genie's agent step |
| **Cost and latency** | Tokens cost money and time | Reported in evals; Sonnet for Genie, Haiku as judge. Infra latency measured: 372–514 ms → 16–37 ms by co-locating the function with the DB |

## Deliberately not used, and why
| Concept | Why not here |
|---|---|
| Inference servers, GPUs, scaling, load balancing | We call a hosted model API; we don't run the model |
| Vector database / RAG | The catalogue is 3,000 rows with **structured** fields; SQL answers "veg, no peanut, ≤ ₹300" exactly, and embeddings would add fuzziness where we need guarantees |
| Fine-tuning | Behaviour problems are fixed with tools, guardrails and prompts, then measured with evals |
| Multi-agent | One agent with good tools does the job; more agents add cost and failure points |
