# Rule evaluation (seed 7)

Scored against the answer key in `data/truth/`. Same data for both rule sets.

## Detection by defect type

| Defect | Kind | Planted | v1 caught (15 rules) | v2 caught (21 rules) |
|---|---|---|---|---|
| date_shifted | looks valid | 996 | 11 (1.1%) | 614 (61.6%) |
| email_domain_typo | looks valid | 987 | 5 (0.5%) | 987 (100.0%) |
| price_x10 | looks valid | 956 | 4 (0.4%) | 516 (54.0%) |
| qty_price_swapped | looks valid | 552 | 95 (17.2%) | 551 (99.8%) |
| rekeyed_duplicate | looks valid | 744 | 4 (0.5%) | 744 (100.0%) |
| unknown_store | looks valid | 575 | 2 (0.3%) | 575 (100.0%) |
| bad_country | obvious | 504 | 504 (100.0%) | 504 (100.0%) |
| bad_date | obvious | 569 | 569 (100.0%) | 569 (100.0%) |
| bad_discount | obvious | 539 | 539 (100.0%) | 539 (100.0%) |
| bad_email | obvious | 1,380 | 1,380 (100.0%) | 1,380 (100.0%) |
| bad_qty_type | obvious | 1,051 | 1,051 (100.0%) | 1,051 (100.0%) |
| duplicate_rows | obvious | 1,333 | 1,333 (100.0%) | 1,333 (100.0%) |
| future_date | obvious | 367 | 367 (100.0%) | 367 (100.0%) |
| line_total_mismatch | obvious | 1,042 | 1,042 (100.0%) | 1,042 (100.0%) |
| negative_qty | obvious | 710 | 710 (100.0%) | 710 (100.0%) |
| null_customer_id | obvious | 2,744 | 2,744 (100.0%) | 2,744 (100.0%) |
| null_store_id | obvious | 1,375 | 1,375 (100.0%) | 1,375 (100.0%) |
| zero_price | obvious | 726 | 726 (100.0%) | 726 (100.0%) |

| Totals | Planted | v1 caught | v2 caught |
|---|---|---|---|
| obvious defects | 12,340 | 12,340 (100.0%) | 12,340 (100.0%) |
| looks valid defects | 4,810 | 121 (2.5%) | 3,987 (82.9%) |

## Precision by rule

Share of each rule's flags that are planted defects. Below 100% means false alarms on clean rows.

| Rule | Severity | Description | Flagged | Planted | Precision |
|---|---|---|---|---|---|
| R002 | Critical | No line exported twice | 1,333 | 1,333 | 100.0% |
| R003 | Major | Customer is known | 2,744 | 2,744 | 100.0% |
| R004 | Major | Store is known | 1,375 | 1,375 | 100.0% |
| R005 | Critical | Quantity is a number | 1,048 | 1,048 | 100.0% |
| R006 | Major | Quantity between 1 and 100 | 802 | 802 | 100.0% |
| R007 | Major | Price between $0.01 and $10,000 | 726 | 726 | 100.0% |
| R008 | Major | Discount between 0% and 90% | 539 | 539 | 100.0% |
| R009 | Critical | Order date is a real YYYY-MM-DD date | 568 | 568 | 100.0% |
| R010 | Major | Order date not after the reference date | 375 | 375 | 100.0% |
| R011 | Minor | Country is CA or US | 504 | 504 | 100.0% |
| R012 | Minor | Email looks like an email | 1,380 | 1,380 | 100.0% |
| R013 | Major | line_total = quantity x unit_price x (1 - discount), within 1 cent | 3,000 | 3,000 | 100.0% |
| R016 | Critical | Quantity is a whole number | 549 | 549 | 100.0% |
| R017 | Major | Store exists in the store table | 575 | 575 | 100.0% |
| R018 | Minor | Price is not an outlier for its category (robust z > 3.5, flag for review) | 1,199 | 920 | 76.7% |
| R019 | Major | Order date falls inside its batch week | 603 | 603 | 100.0% |
| R020 | Minor | Email domain is not a typo of a common domain | 987 | 987 | 100.0% |
| R021 | Critical | Same line not exported again under a new key | 744 | 744 | 100.0% |
