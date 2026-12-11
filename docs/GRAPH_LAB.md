# Graph extraction lab

No Neo4j server, reindexing or alternative LLM required. On Linux, after a normal update, run from the MINT directory:

```bash
bash install_graph_lab.sh
./run_mint.sh
```

Experimental packages are installed online only (PyPI/configured mirror) with installed versions constrained. If resolution fails, do not force upgrades of the core stack. Normal install/update and offline bundles remain unchanged.

1. In System graph select exactly one architecture document and its source role, then read it.
2. Set the confirmed model context window and use the same model in all methods.
3. In the A/B/C/D experiment select the same output reserve (e.g. 13000) and run one or all four methods.
4. A: original strict MINT. B: direct request with line IDs. C: actual LLMEntityRelationExtractor. D: actual LangExtract with examples and source spans. C/D reuse the MINT gateway and no external provider; D uses one pass with a large buffer but may split input (maximum 12 gateway calls per experiment). Equal reserves do not imply equal prompts or actual token usage.
5. Review against a human reference: systems, directions, message types, phases, conditions, protocols and evidence. The synthetic control example has four systems and eleven logical interactions with separate requests, replies, commands and events in the target design. This is an evaluation guide, not a prompt constraint. Check false links, duplicates, omissions and attribute accuracy. A located source span does not establish semantic correctness.
6. Download the private JSON for local review; do not transfer work data outside your authorized environment.

B/C/D results are candidates only, isolated from production maps, document generation and Neo4j writes. Existing A remains unchanged. CI checks integration with synthetic responses, not extraction quality on the real gateway.
