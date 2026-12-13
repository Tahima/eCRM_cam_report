#!/usr/bin/env python3
"""Generate the 3 eCRM campaign report queries from one campaign config (TOML).

Usage:
    python3 generate.py <campaign.toml> [--out <dir>]

Writes <out>/<campaign_id>_daily_raw_report.sql, _live_observation.sql and
_call_checkback.sql (only for the sections present in the config).
"""
import argparse
import re
import sys
import tomllib
from pathlib import Path

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
TABLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$")


def fail(msg):
    sys.exit(f"config error: {msg}")


def q_int(v, where):
    if not isinstance(v, int) or isinstance(v, bool) or v <= 0:
        fail(f"{where}: question id must be a positive integer, got {v!r}")
    return v


def sql_str(s):
    return "'" + str(s).replace("'", "''") + "'"


def alias(a, where):
    if not isinstance(a, str) or not a or '"' in a:
        fail(f"{where}: alias must be a non-empty string without double quotes")
    return a


def date_filter(col, mode, cfg):
    if mode == "custom":
        return f"{col} = :custom_date"
    if mode == "yesterday":
        return f"{col} = CURRENT_DATE - 1"
    if mode == "today":
        return f"{col} = CURRENT_DATE"
    if mode == "range":
        start, end = cfg.get("date_from"), cfg.get("date_to")
        if not start or not end:
            fail("date_filter = 'range' needs date_from and date_to")
        return f"{col} BETWEEN {sql_str(start)} AND {sql_str(end)}"
    fail(f"date_filter must be custom, yesterday, today or range, got {mode!r}")


def columns(section, name):
    cols = section.get("columns", [])
    if not cols:
        fail(f"[{name}] needs at least one [[{name}.columns]] entry")
    out, seen = [], set()
    for i, c in enumerate(cols):
        q = q_int(c.get("q"), f"{name}.columns[{i}]")
        if q in seen:
            fail(f"{name}: question {q} listed twice")
        seen.add(q)
        out.append((q, alias(c.get("alias"), f"{name}.columns[{i}]")))
    return out


def crosstab_parts(qids, indent):
    values = (",\n" + indent).join(f"('{q}')" for q in qids)
    ct_cols = (",\n" + indent).join(f'"{q}" VARCHAR' for q in qids)
    return values, ct_cols


# ---------------------------------------------------------------- daily raw report
def daily(cfg, d):
    cid = q_int(d.get("campaign_id", cfg["campaign_id"]), "daily.campaign_id")
    mode = d.get("date_filter", cfg.get("date_filter", "custom"))
    special = {k: d.get(k) for k in
               ("consumer_name_q", "dob_q", "address_q", "occupation_q", "previous_brand_q")}
    for k, v in special.items():
        if v is not None:
            q_int(v, f"daily.{k}")
    cols = columns(d, "daily")

    # Crosstab categories: explicit list if given, else every question the report reads.
    qids = d.get("questions")
    if qids:
        qids = [q_int(q, "daily.questions") for q in qids]
    else:
        qids = []
        for q in [v for v in special.values() if v] + [q for q, _ in cols]:
            if q not in qids:
                qids.append(q)
    missing = [q for q in [v for v in special.values() if v] + [q for q, _ in cols] if q not in qids]
    if missing:
        fail(f"daily.questions is missing {missing}, which the report reads")

    excluded = [q_int(u, "daily.excluded_user_ids") for u in d.get("excluded_user_ids", [])]
    excluded = list(dict.fromkeys(excluded))

    values, ct_cols = crosstab_parts(qids, "            ")

    sel = []
    if special["consumer_name_q"]:
        sel.append(f'q."{special["consumer_name_q"]}" AS "Consumers Name"')
    if special["dob_q"]:
        sel.append(f'age(q.contact_date, q."{special["dob_q"]}"::date)::VARCHAR AS "Consumer Age"')
    if special["address_q"]:
        sel.append(f'q."{special["address_q"]}" AS "Consumer Address"')
    if special["occupation_q"]:
        sel.append(f'q."{special["occupation_q"]}" AS "Consumer Occupation"')
    sel += ['q.primary_brand AS "Primary Brand"', 'q.secondary_brand AS "Secondary Brand"']
    if special["previous_brand_q"]:
        sel.append('pb.sku_name AS "Previous Brand"')
    sel += [
        "COALESCE(q.ptr, 'None') AS \"PTR\"",
        'q.start_time::VARCHAR AS "Contact Start"',
        'q.end_time::VARCHAR AS "Contact End"',
        '((q.end_time - q.start_time)::TIME)::VARCHAR AS "Contact Duration"',
    ]
    sel += [f'q."{q}" AS "{a}"' for q, a in cols]

    joins = ["LEFT JOIN ecrm.all_locations_region_to_outlet l ON q.location_id = l.outlet_id"]
    if special["previous_brand_q"]:
        joins.append(f'LEFT JOIN ecrm.sku_items pb ON NULLIF(q."{special["previous_brand_q"]}", \'\')::INT = pb.id')
    cluster = d.get("cluster_table")
    if cluster:
        if not TABLE.match(cluster):
            fail("daily.cluster_table must look like schema.table")
        sel.append('cl.cluster_type AS "Cluster Type"')
        joins.append(
            "LEFT JOIN (\n"
            "        SELECT DISTINCT ON (cluster_name, route) cluster_name, route, cluster_type\n"
            f"        FROM {cluster}\n"
            "        WHERE cluster_name IS NOT NULL AND route IS NOT NULL\n"
            "    ) cl ON cl.cluster_name = l.cluster AND cl.route = l.route")
    joins += [
        "JOIN ecrm.users br ON q.user_id = br.id",
        "JOIN ecrm.user_infos ui ON ui.user_id = br.id",
        "JOIN ecrm.campaigns cam ON q.campaign_id = cam.id",
    ]

    agency = ""
    rules = cfg.get("agency", [])
    if rules:
        whens = "\n".join(
            f"        WHEN l.\"region\" IN ({', '.join(sql_str(r) for r in a['regions'])}) THEN {sql_str(a['name'])}"
            for a in rules)
        agency = (f"    CASE\n{whens}\n        ELSE {sql_str(cfg.get('default_agency', ''))}\n"
                  f"    END AS \"Agency\",\n")

    where = f"WHERE br.id NOT IN ({', '.join(map(str, excluded))})" if excluded else ""
    n = ",\n    "
    return f"""-- Daily raw report: campaign {cid} (generated by campaign-reports)
WITH qu_ans AS (
    SELECT *
    FROM CROSSTAB(
        $$
        SELECT
            c.id AS contact_id,
            c.contact_date,
            c.location_id,
            c.campaign_id,
            c.contact_no,
            c.user_id,
            c.otp,
            c."start",
            c."end",
            si.sku_name,
            spms.sku_name,
            mt."name" AS ptr,
            csdm.question_id,
            csdm.answer
        FROM ecrm.contacts c
        JOIN ecrm.contact_survey_data_maps csdm
            ON c.id = csdm.contact_id AND c.contact_date = csdm.contact_date
        LEFT JOIN ecrm.materials mt ON mt.id = c.giveable AND mt.is_deleted IS FALSE
        LEFT JOIN ecrm.sku_items si ON si.id = c.product
        LEFT JOIN ecrm.sku_items spms ON spms.id = c.secondary_brand
        WHERE c.campaign_id = {cid}
            AND {date_filter("c.contact_date", mode, d if "date_filter" in d else cfg)}
            AND csdm.question_id IN ({', '.join(map(str, qids))})
        ORDER BY c.id, csdm.question_id
        $$,
        $$VALUES
            {values}
        $$
    ) AS ct (
        contact_id INT,
        contact_date DATE,
        location_id INT,
        campaign_id INT,
        contact_no INT,
        user_id INT,
        otp VARCHAR,
        start_time TIME,
        end_time TIME,
        primary_brand VARCHAR,
        secondary_brand VARCHAR,
        ptr VARCHAR,
        {ct_cols.replace(chr(10) + "            ", chr(10) + "        ")}
    )
)
SELECT
    q.contact_id AS "Contact ID",
    l."region" AS "Region",
    l."area" AS "Area",
    l."territory" AS "Territory",
    l."point" AS "Distributorspoint",
    l."route" AS "Routes",
    l."cluster" AS "Cluster Name",
    l."outlet" AS "Outlet Name",
    br.username AS "User Name",
    ui.full_name AS "BR name",
    br.uid AS "BR code",
{agency}    cam."name" AS "Campaign Name",
    q.contact_date AS "Contact Date",
    q.contact_no AS "Consumer Number",
    {n.join(sel)}
FROM qu_ans q
{chr(10).join(joins)}
{where};
"""


# ---------------------------------------------------------------- live observation
def live(cfg, d):
    cid = q_int(d.get("campaign_id", cfg["campaign_id"]), "live_observation.campaign_id")
    mode = d.get("date_filter", cfg.get("date_filter", "custom"))
    cols = columns(d, "live_observation")
    values, ct_cols = crosstab_parts([q for q, _ in cols], "        ")
    sel = ",\n    ".join(f'q."{q}" AS "{a}"' for q, a in cols)
    return f"""-- Live observation: campaign {cid} (generated by campaign-reports)
WITH qu_ans AS (
    SELECT *
    FROM CROSSTAB(
        $$
        SELECT jcsm.joint_call_id, jcsm.question_id, jcsm.answer
        FROM ecrm.joint_calls jc
        JOIN ecrm.joint_calls_survey_data_maps jcsm ON jc.id = jcsm.joint_call_id
        WHERE jc.campaign_id = {cid}
        ORDER BY jcsm.joint_call_id, jcsm.question_id
        $$,
        $$VALUES
        {values}
        $$
    ) AS ct (
        joint_call_id INT,
        {ct_cols}
    )
)
SELECT
    jc.id AS "Contact ID",
    loc.region AS "Region",
    loc.area AS "Area",
    loc.territory AS "Territory",
    loc.point AS "Distributorspoint",
    cm."name" AS "Campaign Name",
    sup.username AS "Sup ID",
    sup_i.full_name AS "Sup Name",
    br.username AS "BR ID",
    br_i.full_name AS "BR Name",
    jc.contact_date AS "Contact Date",
    {sel}
FROM qu_ans q
LEFT JOIN ecrm.joint_calls jc ON q.joint_call_id = jc.id
LEFT JOIN ecrm.all_locations_region_to_outlet loc ON jc.location_id = loc.outlet_id
LEFT JOIN ecrm.users br ON jc.ff_id = br.id
LEFT JOIN ecrm.user_infos br_i ON br.id = br_i.user_id
LEFT JOIN ecrm.users sup ON jc.user_id = sup.id
LEFT JOIN ecrm.user_infos sup_i ON sup.id = sup_i.user_id
LEFT JOIN ecrm.campaigns cm ON jc.campaign_id = cm.id
WHERE {date_filter("jc.contact_date", mode, d if "date_filter" in d else cfg)}
    AND jc.campaign_id = {cid};
"""


# ---------------------------------------------------------------- call checkback
def checkback(cfg, d):
    cid = q_int(d.get("campaign_id", cfg["campaign_id"]), "call_checkback.campaign_id")
    mode = d.get("date_filter", cfg.get("date_filter", "custom"))
    cols = columns(d, "call_checkback")
    values, ct_cols = crosstab_parts([q for q, _ in cols], "        ")
    sel = ",\n    ".join(f'q."{q}" AS "{a}"' for q, a in cols)
    return f"""-- Call checkback: campaign {cid} (generated by campaign-reports)
WITH qu_ans AS (
    SELECT *
    FROM CROSSTAB(
        $$
        SELECT scsdm.sup_contact_id, scsdm.question_id, scsdm.answer
        FROM ecrm.supervisor_contacts sc
        JOIN ecrm.supervisor_contact_survey_data_maps scsdm ON sc.id = scsdm.sup_contact_id
        WHERE sc.campaign_id = {cid}
        ORDER BY scsdm.sup_contact_id, scsdm.question_id
        $$,
        $$VALUES
        {values}
        $$
    ) AS ct (
        sup_contact_id INT,
        {ct_cols}
    )
)
SELECT
    sc.id AS "Contact id",
    sup.username AS "FFSup id",
    sup_i.full_name AS "FFSup Name",
    sc.contact_date AS "Verified Date",
    loc.region AS "Region",
    loc.area AS "Area",
    loc.house AS "Distribution House",
    loc.territory AS "Territory",
    loc.point AS "Distributors Point",
    br.username AS "BR id",
    _cats.display_label AS "BR Type",
    br_i.full_name AS "BR Name",
    cm.name AS "Campaign Name",
    {sel}
FROM qu_ans q
JOIN ecrm.supervisor_contacts sc ON q.sup_contact_id = sc.id
JOIN ecrm.contacts c
    ON sc.br_id = c.user_id
    AND sc.contact = c.contact_no
    AND sc.contact_date = c.contact_date
    AND sc.campaign_id = c.campaign_id
JOIN ecrm.all_locations_region_to_outlet loc ON loc.outlet_id = c.location_id
JOIN ecrm.users sup ON sc.user_id = sup.id
JOIN ecrm.user_infos sup_i ON sup_i.user_id = sup.id
JOIN ecrm.users br ON sc.br_id = br.id
JOIN ecrm.user_infos br_i ON br_i.user_id = br.id
JOIN ecrm.campaigns cm ON sc.campaign_id = cm.id
JOIN settings._cats ON br_i.employment_type = _cats.id
WHERE cm.id = {cid}
    AND {date_filter("sc.contact_date", mode, d if "date_filter" in d else cfg)};
"""


REPORTS = [("daily", "daily_raw_report", daily),
           ("live_observation", "live_observation", live),
           ("call_checkback", "call_checkback", checkback)]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config")
    ap.add_argument("--out", default=None, help="output folder (default: next to the config)")
    args = ap.parse_args()

    path = Path(args.config)
    with path.open("rb") as f:
        cfg = tomllib.load(f)
    if "campaign_id" not in cfg:
        fail("campaign_id is required")
    q_int(cfg["campaign_id"], "campaign_id")

    out = Path(args.out) if args.out else path.parent
    out.mkdir(parents=True, exist_ok=True)
    written = 0
    for key, suffix, fn in REPORTS:
        if key in cfg:
            target = out / f"{cfg['campaign_id']}_{suffix}.sql"
            target.write_text(fn(cfg, cfg[key]))
            print(f"wrote {target}")
            written += 1
    if not written:
        fail("no report sections found: add [daily], [live_observation] and/or [call_checkback]")


if __name__ == "__main__":
    main()
