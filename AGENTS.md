# Project maintenance

- The active HybridQA workflow is v6. See README.md for entry points.
- Keep runtime code self-contained. Use fibo_hybridqa._vendor.oak; do not import a sibling Oak repository or change sys.path to load its code.
- Never commit real .env files, API keys, private backups, datasets, large caches or model transcripts. Use the blank example configurations.
- Do not overwrite historical experimental artifacts or reuse their scores after changing code or prompts. Use a new output directory.
- Run checks appropriate to substantive changes and explain changed files/fields in plain Chinese.
- The user authorized committing and pushing significant completed changes to origin. Review the staged diff and sensitive-file exclusions before committing; use descriptive commits and push normally without force.
