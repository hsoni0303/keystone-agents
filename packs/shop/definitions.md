# Shop definitions

<!-- How the shop's measures are defined. Each "## " section is given to the agents that name it under
`definitions:` in examples/shop/keystone.yaml (sales: Sales; service: Service, Returns). Text before the first
section, like this note, is not sent to any agent. -->

## Sales
Revenue is the value of orders placed in the period, after discounts and before tax. Returns are taken off in the
week they come back, not the week of the original order. An order counts once however many lines it has.

## Service
A support ticket is one conversation with a customer, whatever channel it came through. A ticket is open until a
person closes it; open tickets carry no close date. First response time is measured to the first reply from a
person, not to the automatic acknowledgement. Satisfaction counts only the customers who answered the survey.

## Returns
A return is counted in the week the goods come back. Refunded is the money paid back to the customer, which can be
less than the price paid when a return is partial. Each return records one reason, picked by the customer.
