---
title: Email sender guidelines (Gmail)
source: Google (Gmail Help)
url: https://support.google.com/mail/answer/81126
license: Copyright Google, paraphrased with attribution
kind: paraphrase
lang: en
retrieved: 2026-11-28
topic: email marketing, deliverability
---
Paraphrased from Google's Gmail Help article "Email sender guidelines", read on the retrieval date. The article applies to email sent to personal Gmail accounts (@gmail.com and @googlemail.com); requirements for them started in 2024. Thresholds and rules can change: check the original at https://support.google.com/mail/answer/81126

# Email sender guidelines (Gmail)

## Authentication
- All senders must set up SPF or DKIM for their domain. Bulk senders (5,000 or more messages per day to Gmail) must set up SPF, DKIM and DMARC. Messages that are not authenticated can be marked as spam or rejected with a 5.7.26 error.
- Google recommends setting up SPF, DKIM and DMARC for every sending domain, and for the domain that hosts the public website.
- SPF: publish an SPF record that includes every sender for the domain; third-party senders missing from it are more likely to be marked as spam.
- DKIM: turn it on for the sending domain. Sending to personal Gmail accounts requires a DKIM key of 1024 bits or longer; 2048 bits is recommended.
- DMARC: tells receiving servers what to do with messages that fail SPF or DKIM. To pass, the message must be authenticated by SPF or DKIM, or both, and the authenticating domain must be the same domain as in the From: header. Set up DMARC reports to monitor who sends mail from or impersonating your domain.
- If an email service provider is used, verify that it authenticates the domain with SPF and DKIM, and that SPF and DKIM are aligned at the organizational level.
- Use TLS to transmit email (requirement added December 2023).

## Infrastructure
The sending server IP needs a PTR (reverse DNS) record resolving to a hostname, and that hostname must resolve back to the same IP. With a shared IP, other senders' behavior affects everyone's reputation: make sure the shared IP is not on a blocklist and check its reputation in Postmaster Tools.

## Subscriptions and unsubscribing
- Send only to people who want your messages: make sure recipients opt in, confirm each address before subscribing, periodically confirm that recipients want to stay, and consider unsubscribing those who do not open or read your messages.
- Always make unsubscribing easy. Senders of more than 5,000 messages per day must support one-click unsubscribe for marketing and subscribed messages, with both headers: `List-Unsubscribe-Post: List-Unsubscribe=One-Click` and `List-Unsubscribe: <https URL>` (RFC 2369 and RFC 8058). Other options (letting people manage individual lists, auto-unsubscribing addresses that bounce repeatedly) can be offered but do not replace one-click.
- Do not buy email addresses, do not email people who did not sign up, and avoid opt-in boxes that are checked by default (some countries restrict automatic opt-in).
- Frequent spam reports lower the domain's reputation over time.

## Message formatting and honesty
- HTML must follow HTML standards; messages follow RFC 5322; every message has a valid Message-ID; From: contains one email address; single-instance headers (From, To, Subject, Date) appear once; avoid excessively large headers.
- Headers, subject, display names and content must be accurate and not misleading: for example, no "Re:" or "Fwd:" in the subject unless it really is a reply or forward, and no emojis or images next to names to imply verification. Do not hide content with HTML or CSS. Links must be visible and understandable, and sender information clear.
- Display names must identify the sender and nothing else: no subject or message content in them (examples to avoid: "URGENT REQUEST", "Last Chance", "[Product/News] Alert"), no recipient's name, no characters implying a threaded conversation such as "User (2)", no emojis imitating graphic elements, and no @gmail.com domain as display name for bulk email.

## Sending practices
- Send each message category from its own consistent From: address (for example sales@ for receipts, deals@ for promotions, alert@ for notifications), and do not mix content types (no promotions inside receipts). Ideally use one IP, or a different IP per message type.
- Do not impersonate other domains or senders (spoofing), do not mark internal messages as spam, do not send test phishing campaigns from your own domain, and monitor affiliates: remove any that send spam.
- Increase volume slowly and at a steady rate: start with a low volume to engaged users, avoid sudden spikes (for example doubling the previous volume at once) and bursts, ramp the new segment separately after format or infrastructure changes, and reduce volume when bounces or deferrals appear. When Gmail rejects mail with SMTP error 4.7.28 (quota exceeded), stop sending for at least 10 minutes, find the cause, and then resume with a single connection.
- Email service providers are responsible for their clients' sending and should offer an abuse address, keep contact data current and remove clients who send spam. Google does not accept allowlist requests from providers.

## Monitoring
Use Postmaster Tools to see spam rate, reputation, authentication and delivery problems. Keep the reported spam rate below 0.10% and never reach 0.30% or higher. Google does not track open rates and cannot verify third-party open rates, and low open rates do not necessarily indicate deliverability or spam issues. Check that the domain is not flagged by Google Safe Browsing.
