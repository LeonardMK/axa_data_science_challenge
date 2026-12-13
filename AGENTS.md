# AGENTS.md

## Project goal

This is a one-day AXA Data Science Challenge. Use public NYC Citi Bike trip data to explore how Citi Bike and an insurer could work together. NYPD crash data can supplement the analysis. See `Data_Science_Challenge.docx` for the brief.

## Working rules

- Clarify unclear intent with the least effort needed to define the goal and scope. Use the request and repository context first. If material uncertainty remains, ask a focused question before implementing.
- Use English throughout the repository, including code, labels, and documentation.
- Use the shared AXA palette in `src/app/brand.json` for dashboard controls, charts, maps, and legends. Add new colors to the shared palette and document their intended use.
- Follow Robert C. Martin's *Clean Code*.
- Use Polars for all calculations. Use Polars data structures and types as the native format for analytical data.
- Use defaults only for business rules. Set technical options explicitly.
- Do not write code comments. Express intent through names and structure. If an important rationale is unclear from the code, ask whether I want it recorded explicitly.
- Use a dedicated Git worktree and branch for each task. Leave the primary checkout untouched.
- Commit only changes for the task with the pre-commit hooks enabled and passing. Fix issues the hooks report in the code and retry the commit.
- List the acceptance criteria in the pull request and explain how fully each was met, with evidence. A task is complete when its pull request is squash-merged into `main` after the required CI checks pass. Then remove the task worktree and delete its local and remote branches.
