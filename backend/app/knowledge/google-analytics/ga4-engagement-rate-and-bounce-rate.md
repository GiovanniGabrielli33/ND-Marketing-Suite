---
title: GA4 engagement rate and bounce rate
source: Google Analytics Help
url: https://support.google.com/analytics/answer/12195621
license: Copyright Google, paraphrased with attribution
kind: paraphrase
lang: en
retrieved: 2026-11-28
topic: web analytics, GA4 metrics
---
Paraphrased from the Google Analytics Help article "[GA4] Engagement rate and bounce rate", read on the retrieval date. Original: https://support.google.com/analytics/answer/12195621

# GA4: engagement rate and bounce rate

## Definitions
- A session is a period during which a user is engaged with your website or app. An engaged session is a session that meets any of these criteria: it lasts longer than 10 seconds, it has a key event, or it has 2 or more screen or page views.
- Engagement rate is the percentage of engaged sessions on the website or app. Bounce rate is the opposite: the percentage of sessions that were not engaged. Both are defined in terms of engaged sessions, and the is_engaged_session_event has been added to all events to improve the accuracy of the calculation.
- The events first_visit, first_open and session_start are excluded from the calculation of engaged sessions, even if marked as a key event.
- Example: a visitor reads for less than 10 seconds, triggers no events and views no other page; the session is not engaged. If it were the only session, engagement rate would be 0% and bounce rate 100%.

## Seeing the metrics in reports
Most Google Analytics reports do not include them by default. An Editor or Administrator can customize a detail report (not an overview report, which only offers Add Cards): Reports, open the report (for example Pages and screens), Customize report, Report data, Metrics, Add metric, then type "Engagement rate" and "Bounce rate" (if one does not appear it is already in the report), Apply and save. They are added as the last two columns of the table.

## Improving a low engagement rate
Use reports and explorations to see whether it is low everywhere or only for certain channels, source/medium pairs or pages.
- If a few pages have a low rate, check whether the content matches the marketing that sends users there and whether the page offers easy paths to the next step you want.
- If a channel has a low rate, review the marketing for that channel; for example, if users from display bounce, make sure the ads are relevant to the site content.
- If the problem is widespread, check the measurement code: that all pages are tagged correctly and, for apps, that the Google Analytics for Firebase SDK is set up correctly.
