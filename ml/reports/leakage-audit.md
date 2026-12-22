# Leakage audit

Written on 22 December 2026, before any model was trained. It answers one question for every piece of data: **at the moment the model scores an order, could this have been known?** Where the answer is no, the code refuses it, and this document names the check.

Evidence comes from [the exploration notebook](../notebooks/01_explore.ipynb) and from `python -m driftline.ml.audit`, which measures the data and renders the tables marked *generated* below. CI fails if the tables drift from the registry or the committed profile ([`data-profile.json`](data-profile.json)).

## 1. The two scoring moments

| Moment | When | What is new at that moment |
|---|---|---|
| `ordered` | `order_purchase_timestamp` | The basket, the price, the freight charge, the promised date, the addresses, the payment |
| `handed_to_carrier` | `order_delivered_carrier_date` | How long the seller took to approve and hand over, against the seller's own deadline, and how much of the promised window is left |

Each moment has its own model. At `handed_to_carrier` the same features are recomputed with everything known by then.

## 2. The label, and when it becomes known

**Late** means not delivered by the end of the promised day (compared by calendar day). An order with no delivery record at all is late too: the customer did not have it when promised.

**Every label becomes known at the end of the promised day**, whatever the outcome. This is the subtle decision in this audit. The obvious alternative, "an outcome is known when the parcel arrives", is biased: an on-time order is known at delivery (about 10 days after purchase), a late one only after its promise (about 24 days after purchase). At any cut-off date the recent outcomes on record are mostly on-time ones. Measured on this data (notebook, section 4): over weekly cut-offs from June 2017 to August 2018, the true late rate of the previous 30 days' orders averages 7.90%; counted from delivery it reads 2.96%; counted from the end of the promised day it reads 8.26%. A training set or a "recent late rate" feature built the first way would tell the model the world is about 60% safer than it is.

Enforced by: `labels.labels` (one rule for every order), `asof.snapshot` (another order's outcome is visible only after `label_known_at`), and the tests `test_every_label_is_known_at_the_end_of_the_promised_day_whatever_the_outcome` and `test_an_on_time_delivery_does_not_reveal_its_outcome_early`.

## 3. Which orders are scored

Each exclusion is counted under the first rule that removes it.

<!-- generated:population -->
**Scored at `ordered`**

| Step | Orders |
|---|---:|
| All orders in the export | 99,441 |
| minus purchased before 2017 | 329 |
| minus promised after 2018-08-31 (outcome not observed) | 2,064 |
| minus canceled or unavailable (no delivery attempt) | 1,139 |
| minus marked delivered without a delivery time | 8 |
| **Scored** | **95,901** |

Outcomes: 87,674 on time, 6,531 delivered late, 1,696 never delivered. Late (either way): 8,227, 8.6%.

**Scored at `handed_to_carrier`**

| Step | Orders |
|---|---:|
| All orders in the export | 99,441 |
| minus purchased before 2017 | 329 |
| minus promised after 2018-08-31 (outcome not observed) | 2,064 |
| minus canceled or unavailable (no delivery attempt) | 1,139 |
| minus marked delivered without a delivery time | 8 |
| minus never handed to the carrier | 603 |
| minus handover recorded before purchase | 147 |
| minus delivery recorded before handover | 27 |
| minus handed over after the promised day (already late: a rule, not the model) | 334 |
| **Scored** | **94,790** |

Outcomes: 87,503 on time, 6,201 delivered late, 1,086 never delivered. Late (either way): 7,287, 7.7%.
<!-- /generated:population -->

Why each rule exists:

- **Purchased before 2017.** The export has a few hundred orders before then; too sparse to learn from.
- **Promised after 31 August 2018.** Delivery records stop being updated in September 2018: none of the 1,948 delivered orders promised for September is late (table in section 6). Including them would teach the model that the most recent weeks were perfect.
- **Canceled or unavailable.** The order ended without a delivery attempt. That is a different outcome, not a late parcel.
- **Marked delivered without a delivery time.** The outcome is unknown.
- **At handover only:** orders never handed over are not at that moment; handovers recorded before purchase, and deliveries recorded at or before handover, are impossible orderings (data errors); and an order **handed over after its promised day is already late**. Scoring it would let the model take credit for a certainty. The console flags those by rule.

## 4. Every column, and when it is known

`key` columns join tables and are never features by themselves. `static` columns are reference data treated as constant. An `event` column is known from the timestamp named, on the same order; before that it is masked. A `forbidden` column never reaches feature code.

<!-- generated:columns -->
| Table | Column | Availability | Why |
|---|---|---|---|
| orders | `order_id` | key | Identifier for joins. |
| orders | `customer_id` | key | Identifier for joins. One customer_id per order. |
| orders | `order_status` | **forbidden** | The status at export time (delivered, shipped, canceled...). It encodes the outcome, so it is never a feature and never filters the population except through the label rules in labels.py. |
| orders | `order_purchase_timestamp` | known from `order_purchase_timestamp` | The order exists from this moment. The 'ordered' scoring moment. |
| orders | `order_approved_at` | known from `order_approved_at` | Payment approval. Known from when it happens; after the 'ordered' moment. |
| orders | `order_delivered_carrier_date` | known from `order_delivered_carrier_date` | Handover to the carrier. The 'handed_to_carrier' scoring moment. |
| orders | `order_delivered_customer_date` | known from `order_delivered_customer_date` | Delivery to the customer. The label is derived from it. Masked until it happens, so it can describe other, finished orders but never the order being scored, which by definition is not yet delivered. |
| orders | `order_estimated_delivery_date` | known from `order_purchase_timestamp` | The promised date shown at checkout, known from purchase. |
| items | `order_id` | key | Identifier for joins. |
| items | `order_item_id` | known from `order_purchase_timestamp` | Item sequence number; its count is basket size. |
| items | `product_id` | key | Identifier for joins. |
| items | `seller_id` | key | Identifier for joins. |
| items | `shipping_limit_date` | known from `order_purchase_timestamp` | The seller's handover deadline. Always 2 or more days after purchase and sometimes before approval, so it is set at purchase. |
| items | `price` | known from `order_purchase_timestamp` | Item price at checkout. |
| items | `freight_value` | known from `order_purchase_timestamp` | Shipping charge at checkout. |
| payments | `order_id` | key | Identifier for joins. |
| payments | `payment_sequential` | known from `order_purchase_timestamp` | Payment method sequence at checkout. |
| payments | `payment_type` | known from `order_purchase_timestamp` | Payment method chosen at checkout. |
| payments | `payment_installments` | known from `order_purchase_timestamp` | Instalments chosen at checkout. |
| payments | `payment_value` | known from `order_purchase_timestamp` | Amount charged at checkout. |
| reviews | `review_id` | **forbidden** | Review identifier. The whole table is post-outcome. |
| reviews | `order_id` | **forbidden** | Join key of a forbidden table. |
| reviews | `review_score` | **forbidden** | Written after delivery, or after the promised date when the parcel is late. |
| reviews | `review_comment_title` | **forbidden** | Post-outcome free text. |
| reviews | `review_comment_message` | **forbidden** | Post-outcome free text. |
| reviews | `review_creation_date` | **forbidden** | The survey is sent at delivery or at the promised date, whichever is first. A review that exists before delivery therefore means the parcel is late. |
| reviews | `review_answer_timestamp` | **forbidden** | Post-outcome. |
| customers | `customer_id` | key | Identifier for joins. |
| customers | `customer_unique_id` | key | The person behind several customer_ids. History is usable only as of time. |
| customers | `customer_zip_code_prefix` | static | Delivery address, fixed per order. |
| customers | `customer_city` | static | Delivery address, fixed per order. |
| customers | `customer_state` | static | Delivery address, fixed per order. |
| sellers | `seller_id` | key | Identifier for joins. |
| sellers | `seller_zip_code_prefix` | static | Seller location; one value per seller. |
| sellers | `seller_city` | static | Seller location; one value per seller. |
| sellers | `seller_state` | static | Seller location; one value per seller. |
| products | `product_id` | key | Identifier for joins. |
| products | `product_category_name` | static | Catalogue attribute. The export is a single snapshot, so a later edit would leak; accepted as a residual risk because sellers rarely change these. |
| products | `product_name_lenght` | static | Catalogue attribute. The export is a single snapshot, so a later edit would leak; accepted as a residual risk because sellers rarely change these. |
| products | `product_description_lenght` | static | Catalogue attribute. The export is a single snapshot, so a later edit would leak; accepted as a residual risk because sellers rarely change these. |
| products | `product_photos_qty` | static | Catalogue attribute. The export is a single snapshot, so a later edit would leak; accepted as a residual risk because sellers rarely change these. |
| products | `product_weight_g` | static | Catalogue attribute. The export is a single snapshot, so a later edit would leak; accepted as a residual risk because sellers rarely change these. |
| products | `product_length_cm` | static | Catalogue attribute. The export is a single snapshot, so a later edit would leak; accepted as a residual risk because sellers rarely change these. |
| products | `product_height_cm` | static | Catalogue attribute. The export is a single snapshot, so a later edit would leak; accepted as a residual risk because sellers rarely change these. |
| products | `product_width_cm` | static | Catalogue attribute. The export is a single snapshot, so a later edit would leak; accepted as a residual risk because sellers rarely change these. |
| categories | `product_category_name` | key | Identifier for joins. |
| categories | `product_category_name_english` | static | Translation of a category name. |
| geolocation | `geolocation_zip_code_prefix` | key | Identifier for joins. |
| geolocation | `geolocation_lat` | static | Coordinates of a postcode prefix. |
| geolocation | `geolocation_lng` | static | Coordinates of a postcode prefix. |
| geolocation | `geolocation_city` | static | Place name of a postcode prefix. |
| geolocation | `geolocation_state` | static | State of a postcode prefix. |
<!-- /generated:columns -->

### The forbidden columns, and the evidence against them

**The reviews.** Olist sends its survey when the parcel arrives or when the promised date passes, whichever comes first. So a review that exists before delivery is itself a sign of lateness. Measured:

<!-- generated:evidence -->
| Measurement | Value |
|---|---:|
| Orders whose handover is recorded before purchase | 166 |
| Orders whose delivery is recorded at or before handover | 32 |
| Orders approved before purchase | 0 |
| Reviews created before the parcel arrived | 8,320 of 96,359 (8.6%) |
| Late rate of those orders | 64.4% |
| Late rate of orders reviewed after delivery | 1.2% |
| Promise days after purchase, minimum | 2 |

Late rate by promised month at the end of the export (delivered orders, as exported):

| Promised month | Delivered orders | Late | Late rate |
|---|---:|---:|---:|
| 2018-05 | 7,840 | 345 | 4.4% |
| 2018-06 | 4,576 | 323 | 7.1% |
| 2018-07 | 7,118 | 109 | 1.5% |
| 2018-08 | 9,181 | 553 | 6.0% |
| 2018-09 | 1,948 | 0 | 0.0% |
| 2018-10 | 50 | 0 | 0.0% |
<!-- /generated:evidence -->

A model given anything derived from reviews, even "has this order been reviewed yet", would look excellent in validation and be useless in production. The registry marks the whole table forbidden, the loader never reads it, and `driftline.ml.audit` is the only module that opens it, to produce the measurements above.

**`order_status`** is the status at the time of the export, months after the outcome: `delivered`, `shipped` (never arrived), `canceled`. It encodes the label. It is used only by the population rules in `labels.py`, never as a feature.

**`order_delivered_customer_date`** is the outcome itself. It is an `event`, masked until it happens, so by construction it can describe other orders that have finished but never the order being scored. Feature code may not even name it.

## 5. Features built from other orders' history

Rates such as "this seller's recent late rate" or "late rate into this state in the last 14 days" are the most useful features and the easiest to leak. Two rules apply:

1. **Only outcomes known at the scoring instant count**: another order's lateness enters a rate only after the end of its promised day (section 2). Counting it from delivery would under-count lateness, as measured above.
2. **The reference definition is the as-of view.** `asof.snapshot(raw, labels, t)` builds the world as known at `t`: later orders do not exist, later events are masked, forbidden columns are absent, outcomes are hidden until known. It is too slow to build one snapshot per order for training. The fast feature builders (milestone 2) use sorted, cumulative joins, and a test checks them against the reference on sampled orders.

The property tests in `tests/ml/test_asof.py` check, on random worlds and random instants, that no snapshot shows anything from after its instant, and that **at its own scoring moment no order ever sees its own outcome or delivery time**.

## 6. Data quality

Handovers recorded before purchase (166), deliveries recorded at or before handover (32), and the censored tail are measured in the evidence table above. The scored populations exclude them (section 3). No approval precedes its purchase. Every promise is at least 2 days after purchase, so at the `ordered` moment no outcome can already be known.

## 7. Validation without leakage

No random splits. Lateness has distinct regimes (Black Friday 2017, a surge in February and March 2018, the truckers' strike in May 2018 and a collapse after it; notebook, section 2), and a random split would mix them. The validation protocol, including the holdout and the rule for choosing a model, is fixed in [`protocol.md`](protocol.md), committed before any model was fitted. In short:

- **Purge:** a model trained at cut-off `C` uses only orders whose label was known by `C`.
- **Embargo:** it is evaluated on orders reaching the scoring moment from `C + 7 days`, so the gap between training and use matches a weekly deployment.
- **Expanding window:** each fold trains on everything known before it.

## 8. Residual risks

- **Catalogue attributes are a snapshot** taken at export time. A seller who corrected a product's weight after a late delivery would leak. Accepted: sellers rarely change these, and no column records when they did.
- **Never delivered may mean never recorded.** Some of the 1,696 orders with no delivery record may have arrived. The evaluation reports results with and without them.
- **Postcode coordinates** come from a public table with several points per prefix; a median per prefix is used. This is reference data and does not leak, but it is approximate.
- **Repeat customers** share a `customer_unique_id`. Any customer-history feature must be as of the scoring instant, like every other rate.
- **This audit looked at the whole period**, including months that will be held out. The protocol was written knowing that the late rate collapses in June 2018 and rises again in August. It does not depend on those facts, and it is fixed before any model sees the holdout.

## 9. How each guard is enforced

| Guard | Check |
|---|---|
| Every source column is in the registry, with a kind and a reason | `data.read_table` refuses any file whose header differs (`test_the_loader_refuses_a_file_with_an_unaudited_column`) |
| Forbidden tables are never loaded | `test_the_reviews_are_never_read` |
| Feature code cannot name a forbidden or label-source column | architecture rule `leakage-columns`, canaries `review_score_in_features.py` and `delivery_time_constant_in_features.py` |
| The rule protects exactly what the registry forbids | `test_the_checker_protects_exactly_the_columns_the_registry_forbids` |
| A snapshot holds nothing from after its instant | `test_no_snapshot_ever_shows_anything_from_after_its_instant` (Hypothesis) |
| No order sees its own outcome when scored | `test_at_its_own_scoring_moment_an_order_never_sees_its_own_outcome` (Hypothesis) |
| This document matches the registry and the measured data | `python -m driftline.ml.audit --check` in CI |
