---
name: campaign-reports
description: Generate the 3 standard eCRM campaign report SQL queries (daily raw report, live observation, call checkback) for a new or existing campaign. Use when the user starts a new campaign, gives a campaign id with its survey questions, or asks for the daily / live observation / checkback report of a campaign.
---

# Campaign reports

Every campaign needs the same 3 PostgreSQL reports, built with `crosstab` (the `tablefunc` extension).
Only these parts change from one campaign to the next:

- the campaign id or ids
- the question ids in each survey, and the column name for each answer
- for the daily report, which question holds the consumer's name, date of birth, address, occupation and previous brand
- the date filter, the excluded test users, the agency-by-region rules and the optional cluster table

Do not write the SQL by hand. Fill in a TOML config and run the generator, so all 3 reports always keep the same structure.

## Steps

1. Get from the user:
   - the campaign id (and separate ids for live observation or checkback if they use another campaign)
   - the question list for each of the 3 surveys: question id plus a short meaning

   Accept the list in any form, such as a pasted table, a screenshot, a spreadsheet or the old query.
   If the user only has the question text, ask for the ids.
2. Copy `examples/campaign_161.toml` (in this skill's folder) to `campaign_<id>.toml` in the user's working folder.
   Fill it in:
   - Write aliases in `snake_case` from each question's meaning, following the example's style (`telling_about_x`, `asking_about_x`, `showing_av`).
   - Keep the questions in the order the user gave.
   - Leave out a section the campaign does not need.
3. Run the generator:

   ```bash
   python3 "<skill folder>/scripts/generate.py" campaign_<id>.toml --out reports/
   ```

   It writes `<id>_daily_raw_report.sql`, `<id>_live_observation.sql` and `<id>_call_checkback.sql`.
   A `config error:` line names the field to fix.
4. Show the user the files and the question-to-column mapping as a short table, so they can check the aliases.

## Notes

- `date_filter = "custom"` puts `:custom_date` in the query. Their SQL client or BI tool asks for it, the same as in the original reports.
- In the daily report, an empty previous-brand answer becomes NULL instead of failing the `::INT` cast.
- "Cluster Type" appears only when `daily.cluster_table` is set.
