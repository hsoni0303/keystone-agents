# The shop pack

An example pack for a small home-goods shop with three stores (North, South, East). People ask about **sales**
(revenue, orders, best-selling products), **customer service** (support tickets, response times, satisfaction) and
**returns** (units sent back and money refunded).

It is used by the example project in [`examples/shop`](../../examples/shop), which defines the team that uses it: a
lead agent (`shop_lead`) and two members, `sales` and `service`. The sample data there is fixed, so answers can be
checked: revenue this week is $40,600.50 across 491 orders.

What a pack is, and every file's full reference: [packs/README.md](../README.md).

```bash
keystone check -p examples/shop      # validate the project and this pack
keystone dev -p examples/shop        # ask questions in the terminal
keystone serve -p examples/shop      # serve the agents over AG-UI
```

## The files

| File | What it holds here |
|---|---|
| [`pack.yaml`](pack.yaml) | The pack's name, and `shop_lead` as the agent people talk to. |
| [`prompts/system.md`](prompts/system.md) | Two sentences every agent gets: what the shop is, and to say which stores and period a figure covers. |
| [`definitions.md`](definitions.md) | How Sales, Service and Returns are measured. `sales` gets the Sales section; `service` gets Service and Returns. |
| [`glossary.yaml`](glossary.yaml) | Five words with a set meaning: revenue, basket, first response time, satisfaction, return rate. |
| [`dictionary.yaml`](dictionary.yaml) | The meaning and unit of every field the four data tools return, and which lists add up to which totals. |
| [`display.yaml`](display.yaml) | Figures in US dollars, dates as "21 Dec 2026", times in UTC. |
| [`calendar.yaml`](calendar.yaml) | The financial year starts in February; weeks start on Monday. |
| [`labels.yaml`](labels.yaml) | "Shop assistant" for `shop_lead`, and names for the other agents and for columns. |
| [`data_rules.yaml`](data_rules.yaml) | Master lists: store codes, sales channels and ticket categories with their names. |

The four data tools themselves are Python functions in
[`examples/shop/shop_tools/data.py`](../../examples/shop/shop_tools/data.py); the pack only describes what they return:

| Tool | Returns | Used by |
|---|---|---|
| `sales_by_store` | revenue and orders per store, for this week up to today or the same days of last week | `sales` |
| `top_products` | best-selling products by revenue | `sales` |
| `support_tickets` | tickets opened and closed per category, median first-reply hours, satisfaction | `service` |
| `returns_by_product` | units returned and money refunded per product, with the most common reason | `service` |

## One question, file by file

Someone asks the shop assistant: **"What was revenue by store this week?"**

1. **Instructions.** `shop_lead` starts with `prompts/system.md` ("…say which stores and which period a figure
   covers") and the list of glossary terms. It hands the question to `sales`, whose instructions also carry the
   `## Sales` section of `definitions.md`: revenue is after discounts and before tax, and returns come off in the
   week they come back.

2. **The question's words.** "Revenue" is a glossary term, so its meaning and its caution (*not profit*) are put
   beside the question. Had the person said "takings", the same term would have matched through `also`.

3. **The data.** `sales` calls `sales_by_store`. keystone holds what comes back and labels each field from
   `dictionary.yaml`: `rows.revenue` is "revenue in the period" in `money:USD`, `rows.orders` is a `count`. The model
   sees each figure as a reference to cite, such as `{p1.rows[0].revenue}`, never as a number to copy. `period` says that
   the figures cover the days from `from` to `to`, so code states them under the answer.

4. **The answer.** The agent writes its answer with references in place of figures. Checks make sure every
   reference exists and that no number was typed in by hand. Then code fills in the figures using `display.yaml`:
   `18420.0` becomes **$18,420** and `40600.5` becomes **$40,600.50**. Code also checks
   that the three stores' revenue adds up to `total_revenue`, as `dictionary.yaml` declares.

A question about service works the same way through the `service` member: "first response time" is a glossary
term (measured to the first reply from a person, not the automatic acknowledgement), and
`rows.first_response_hours` is shown as, for example, "3.5 hours" because its unit is `quantity:hours`.

## Things worth noticing

- **Two meanings.** "Basket" and "return rate" are marked `two_meanings: true`: the agent must say which reading it
  took. Return rate, for example, could be per product or for the whole shop.
- **Misreadings.** "Satisfaction" warns that it is the share of customers *who answered the survey*, not of all
  customers: the mistake a reader is most likely to make.
- **Totals that must agree.** `dictionary.yaml` declares that store revenues sum to the total, ticket counts sum
  across categories, and refunds sum across products.

## Adapting it

To make a pack for your own business, copy this folder and change it in this order: `pack.yaml`, then one tool's
entry in `dictionary.yaml`, then `definitions.md`, then the glossary. Run `keystone check` after each change. The
full guide is in [packs/README.md](../README.md#writing-your-own-pack).
