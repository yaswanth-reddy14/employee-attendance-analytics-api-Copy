# Decisions

1. **Indexes.** Unique employee code and employee/date indexes enforce identity and one daily record. Date/code supports global lists and month scans; status/date/code supports filtered lists; employee/punch supports latest punch selection. Employee department/code supports sorted lists, joined_on/department supports monthly eligibility, and department/joined_on supports daily headcount. I rejected a standalone status index: it cannot also serve the required ordering. Startup creates these idempotently.

2. **Punch-in race.** Both requests validate and attempt insertion. MongoDB's unique employee/date index accepts one; the other gets DuplicateKeyError, translated to 409. There is no pre-read uniqueness guarantee. Punch-out and corrections compare the previously read state before updating. Corrections append history in that same atomic write.

3. **Ties.** MongoDB `$rank` assigns competition ranks by total late minutes. Filtering rank <= limit happens afterward, retaining every cutoff tie. Employee code orders tied rows deterministically.

4. **Headcount.** Summary starts from eligible employees, then looks up monthly log totals. An empty lookup still contributes one employee. Hours are summed and divided by record count, avoiding averages of averages.

5. **100x data.** I would measure query plans first, then consider indexed daily summaries updated with corrections. This trades simpler reads for more difficult consistency and rebuilding.
