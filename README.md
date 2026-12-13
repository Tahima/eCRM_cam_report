# eCRM_cam_report
Daily, Live, Call checkback report


A Claude Code plugin. For each new campaign it generates the 3 eCRM reports:

- **Daily raw report**: `ecrm.contacts` + `contact_survey_data_maps`
- **Live observation**: `ecrm.joint_calls` + `joint_calls_survey_data_maps`
- **Call checkback**: `ecrm.supervisor_contacts` + `supervisor_contact_survey_data_maps`

## Use it with Claude

Tell Claude: "Campaign 210 started. Make the 3 reports. The questions are …"
The `campaign-reports` skill writes the config and generates the SQL.

## Use it without Claude

```bash
cp skills/campaign-reports/examples/campaign_161.toml campaign_210.toml
# edit campaign_id, the question ids and the aliases
python3 skills/campaign-reports/scripts/generate.py campaign_210.toml --out reports/
```

The generator needs only Python 3.11+, with no extra packages.

## Install

Push this folder to a GitHub repository, then in Claude Code:

```
/plugin marketplace add Tahima/eCRM_cam_report
/plugin install campaign-reports@campaign-reports
```

To try it locally: `claude --plugin-dir ./eCRM_cam_report`
