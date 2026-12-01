# AutoDoctor Codex development records

These instructions apply to Codex work in this repository. Kiro's separate rules are in `.kiro/`.

After completing a substantial feature implementation or resolving a significant bug, record the work in the existing Notion page [개발](https://app.notion.com/p/42979792fb098075ae02e7fe43a7fe93) before the final response. Use the connected Notion tools. Fetch the page first, preserve its existing content, and append a new entry under the current date in Asia/Seoul. If an entry for that date already exists, add another numbered work item; never replace earlier entries. Do not record routine questions, read-only reviews, formatting changes, or documentation about the logging workflow itself. Do not duplicate an entry already written for the same work.

Write about the problem-solving process and decisions, using these ten fields:

1. Purpose and background
2. Previous problem
3. Cause of the problem (or “not applicable” for new work)
4. Options considered
5. Chosen solution and reason
6. Files changed and essential code
7. Tests actually run and observed results
8. Failed attempts and how they were resolved
9. User decisions or requests versus work performed by Codex
10. Future improvements

Separate verified facts from assumptions. Never claim a test, deployment, performance result, or AWS integration was verified unless it actually was. Omit API keys, credentials, tokens, account identifiers, personal information, private URLs, and user audio contents. Summarize sensitive paths rather than copying them. Include a link to the relevant public commit or PR when one exists. Keep the entry concise enough to read, while retaining the reasoning behind decisions.

If the Notion connector is unavailable or the write fails, do not claim the entry was saved. Finish the coding task, provide the unsaved entry or a concise record in the final response, and identify what blocked the Notion write. This rule does not authorize changing Notion sharing settings or creating a scheduled automation.
