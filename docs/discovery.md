# Discovery note

*Living doc. I update it as I build and learn more.*

## Who uses this
- **Customers** whose cash-on-delivery order failed to deliver (an NDR). They need an easy way to fix it on chat, in their own language.
- **Dellivery's NDR desk** (Fatima's team, 40 people). They need one screen to see every conversation and jump in on any of them.
- **Ritu** (head of operations). She wants to see how many shipments we rescued and what each rescue cost.

## The problem today
When a delivery fails, the desk calls customers from a spreadsheet. They reach only about 35% of them, usually after the shipment is already headed back to the brand (RTO). Each RTO costs the brand ₹150–200, and brands are leaving Dellivery over it.

## What I'm building
Two screens with an agent between them:
1. **A chat page for the customer.** The agent messages them about the failed delivery, in their language, and works out the fix: a new delivery slot, a corrected address, or paying online instead of cash.
2. **An ops console for the desk.** It shows every conversation, lets a person take over any of them, and has a metrics panel for Ritu.
3. **The agent** writes each fix into Dellivery's TMS so the courier sees it on the next run.

## The finance story
Fewer returns is the win, since each RTO costs ₹150–200. Every rescue also costs a bit in AI calls, and Ritu wants that under ₹10 per rescued shipment. If a rescue costs about ₹1 and saves ₹150, that's the story.

## The TMS and why it's tricky
- **Rate limit:** 30 requests a minute. Going over gets a 429 error that says how long to wait.
- **Pages:** NDRs come 50 at a time, so I keep fetching until there are no more pages.
- **500 errors:** the TMS server sometimes fails. I retry, waiting longer each time (1s, 2s, 4s), then give up.
- **Double booking:** a write can go through even when its response gets lost. If I retry blindly, the courier gets the same shipment twice. So every write sends an `Idempotency-Key` that stays the same across retries (like `AWB123-reattempt`), and the TMS ignores the repeat.

## What I'm NOT building
-

## Things that can go wrong
-

## Questions I'd ask Dellivery
- **How soon after a failed delivery does a shipment get sent back (RTO)?** If it's sent back right away, even a reply within 30 minutes can't save it. The data shows shipments get at least a second attempt (half the NDRs are attempt 2), so there seems to be a window, but I need to know how long it is and what decides it.
