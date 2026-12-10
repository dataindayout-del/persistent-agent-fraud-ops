# Northstar fraud playbook (v0 - seed)

Starting rules written by the fraud team on day 0. Expect them to be incomplete; update them
from analyst feedback.

## Signals of fraud
- Vendor risk score of 80 or more: treat as fraud.
- Purchases where the merchant or IP country differs from the customer's home country: suspicious.
- Online purchases from a device that is not the customer's primary device: suspicious.
- Several high-value electronics or jewelry purchases in a short window: likely stolen card.

## Actions
- Two or more fraud signals on the same customer on the same day: open a case.
- Vendor score 90+ with high-value online purchases: request a freeze.

## Known gaps
- (none recorded yet)
