# Security policy

## Supported versions

Security fixes are made only on the latest release. The extension is in development (0.x) and has not received a formal
security audit.

## What the extension protects

- **Nothing is saved or published by the AI.** Suggestions are returned to the edit form, and catalogue proposals wait
  in their own table; a dataset changes only when an editor uses a suggestion and saves, or applies a proposal (after
  ticking that it has been read), and then as that editor through CKAN's own update action.
- **Who may start AI calls.** Only signed-in users who may edit the dataset, or create one for a new draft (never an
  anonymous visitor, also where anonymous visitors may create datasets); the catalogue's proposals only from the command line. Requests through the queue can be limited per user,
  per minute and in total, with a circuit breaker (see "Background jobs and limits" in the README); the limits per
  minute and per day are off by default (0).
- **Who sees proposals.** An editor sees and applies proposals only for datasets they may edit; sysadmins see all.
  The instruction to the AI and the fields it translates are changed only by sysadmins.
- **What goes to the AI service.** The texts to translate, of private datasets too, are sent to the AI service chosen
  in ckanext-ai-connector. Choose a service whose terms suit the catalogue's data.
- **The AI connection and its keys** belong to [ckanext-ai-connector](https://github.com/bjornhagstrom/ckanext-ai-connector),
  which has its own security policy.

Reports about any way around these are especially welcome.

## Reporting a vulnerability

Do not open a public issue for a suspected vulnerability. Use GitHub's **Report a vulnerability** function in the
repository's Security tab. The maintainer will acknowledge the report, assess impact and coordinate a fix and disclosure.
If private vulnerability reporting is temporarily unavailable, open a public issue containing no sensitive detail and ask
the maintainer for a private contact channel.

Do not include live credentials, API keys, personal data or data copied from a production CKAN installation in a report.
