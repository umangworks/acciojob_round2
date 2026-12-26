# Discovery note

*Started on day 1, rewritten on 26 Dec to match what I built.*

## Who uses this
- **Customers** whose cash-on-delivery order failed to deliver (an NDR). They need an easy way to fix it on chat, in their own language.
- **Dellivery's NDR desk** (Fatima's team, 40 people). They need one screen to see every conversation and take over any that is still running.
- **Ritu** (head of operations). She wants to see how many shipments we rescued and what each rescue cost.

## The problem today
About 18% of cash-on-delivery shipments fail on the first attempt. The desk calls those customers from a spreadsheet and reaches only about 35% of them, usually after the shipment is already headed back to the brand (RTO). Each RTO costs the brand ₹150–200, and brands are leaving Dellivery over it.

## What success looks like
Dellivery's targets for 4 weeks:

| Metric | Target |
|---|---|
| RTO rate on pilot brands | 31% today, below 24% |
| Re-attempt success | above 70% |
| Median time to resolve | under 2 hours |
| AI cost per rescued shipment | under ₹10 |

On the 300 sample chats, a rescue cost about ₹0.10 in AI calls. Each one can save the brand ₹150–200. That's the finance story.

I'd run it for a week and watch the metrics before anyone trusts it. My console shows what the bot booked, not what got delivered, so I'd compare the chat statuses with the TMS timeline.

## What I'm building
1. **A chat page for the customer.** The bot asks about the failed delivery in English, Hinglish, Hindi or Tamil, and works out the fix: a new slot, a corrected address, or paying online instead of cash. If they don't want the parcel, it goes back.
2. **An agent behind it.** The AI only reads what the customer means. Code checks it, asks the customer to confirm, and only then writes it to Dellivery's TMS. If the customer goes silent, they get one reminder, then the chat goes to the desk.
3. **An ops console for the desk.** It shows every conversation, lets a person take over, and has the metrics for Ritu.

## The TMS and why it's tricky
- **Rate limit:** 30 requests a minute. I space my calls 2 seconds apart. If I still get a 429, I wait as long as it says.
- **Pages:** NDRs come 50 at a time. When one gets fixed it leaves the list and the rest shift up, so I read every page from the start each time. Otherwise I'd miss new ones.
- **500 errors:** the TMS sometimes fails. I try 5 times, waiting longer each time. If a customer's fix still can't be saved, the chat goes to the desk.
- **Double booking:** a write can go through even when its response gets lost. If I retry blindly, the courier gets the same shipment twice. So every write sends an `Idempotency-Key` made from the shipment number, the action and its details. A retry sends the same key, and the TMS ignores the repeat.

## What I'm NOT building
- **Brand-specific tone and settings.** It means many more reply templates and unnecessary complexity. In 5 days I'd rather finish the core features and reach more customers than pick words for each brand.
- **Sending the chat link by SMS.** This is what I'd build next with more time. It would make this feel like a real product and not a sandbox prototype.
- **More than one reminder.** Ritu said one reminder, then it goes to her team. If the customer replies after that, the desk answers, not the bot.
- **A helpline number.** The bot can already hand a chat to a person.
- **WhatsApp or Telegram.** I'm using my own web chat page.
- **Voice calls.** Chat gives me more control. The AI never writes to the customer: every bot reply is a fixed template, so it can't promise a discount. On a call the AI would be talking freely in real time, and I couldn't control what it says as tightly. It would also add a lot of complexity, and I expect it would go past the ₹10 per rescue limit. I have not measured that.

## Things that can go wrong
- **The customer confirms the wrong thing.** The chat closes after they confirm, so they can't come back and change it. Next fix: let them reopen the chat until the courier leaves.
- **An address reaches the AI.** Code spots addresses by their numbers, like a pincode. An address typed without one can slip through. This is the riskiest one, because legal said no addresses in AI logs.
- **The Tamil is wrong.** No Tamil speaker has checked those replies, so a customer may misunderstand.
- **"Rescued" looks better than it is.** It means the fix was booked, not that the parcel was delivered.
- **The TMS gets busy.** Finding new NDRs and saving live chats share the same 30 calls a minute, so a customer's Confirm can wait behind a long read.

## Questions I'd ask Dellivery
- **How soon after a failed delivery does a shipment get sent back (RTO)?** If it's sent back right away, even a reply within 30 minutes can't save it. Half the NDRs in the data are second attempts, so there seems to be a window. I need to know how long it is and what decides it.
