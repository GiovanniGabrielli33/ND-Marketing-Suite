---
title: Search Engine Optimization (SEO) Starter Guide
source: Google Search Central
url: https://developers.google.com/search/docs/fundamentals/seo-starter-guide
license: CC BY 4.0
kind: paraphrase
lang: en
retrieved: 2026-11-28
topic: SEO
---
Condensed from Google Search Central, "SEO Starter Guide: The Basics" (page last updated 2025-12-10), licensed CC BY 4.0. Changes were made: the original was shortened and reworded. Access the full guide at https://developers.google.com/search/docs/fundamentals/seo-starter-guide

# SEO Starter Guide

## What SEO is
SEO (search engine optimization) is about helping search engines understand your content and helping users find your site and decide whether to visit it. There are no secrets that automatically rank a site first. Following best practices makes it easier for search engines to crawl, index and understand the content.

## How long until changes show
Every change takes time to be reflected: some a few hours, others several months. Wait a few weeks before judging whether your work had a beneficial effect, and iterate if the results are not satisfying.

## Help Google find your content
Check whether Google already found the site with the `site:` search operator. Google mainly finds pages through links from pages it already crawled; other sites linking to you happens naturally over time and you can encourage it by promoting your site. A sitemap (a file listing the URLs you care about) can be submitted, but it is not required. Google should see the page the way a user does, so do not block CSS or JavaScript; the URL Inspection Tool in Search Console shows how Google sees a page. To keep a page out of results, use the documented ways to prevent content from appearing in search results.

## Organize the site
- Use descriptive URLs with words useful to users (for example `/pets/cats.html`), not random identifiers. URLs can appear as breadcrumbs in results.
- Group topically similar pages in directories; on sites with thousands of URLs this helps Google learn how often each section changes.
- Reduce duplicate content: each piece of content should be reachable through one URL. Redirect non-preferred URLs, or use `rel="canonical"` when you cannot redirect. Duplicate content is not a spam-policy violation, but it wastes crawling and confuses users.

## Make the site interesting and useful
Compelling, useful content likely influences presence in search results more than any other suggestion in the guide. Such content generally is easy to read and well organized (paragraphs, headings, no spelling or grammar mistakes), unique (do not copy others' content, do not just rehash what is already published), up to date (update or delete outdated content), and helpful, reliable and people-first (provide expert or experienced sources).
- Anticipate the words readers search for: experts and newcomers use different terms (for example "charcuterie" versus "cheese board"). Google's language systems can relate a page to many queries even if you did not use the exact terms.
- Do not let ads or interstitials become so distracting that they make the content hard to read or use.

## Links
Most new pages Google finds come through links. Write good link text (anchor text) that tells users and Google what the linked page contains. Link when it adds context, but only to resources you trust; for untrusted pages, and for every link posted by users in comments or forums, add `nofollow` or a similar annotation.

## Influence how the site looks in Google Search
- Title link: the headline of the result is built from the `<title>` element and other headings on the page. A good title is unique to the page, clear and concise, and accurately describes the page; it can include the site or business name and other key information such as location.
- Snippet: the description under the title is usually built from the page content, and sometimes from the meta description. A good meta description is short, unique to the page and includes the most relevant points; it is one or two sentences.

## Images and video
- Use sharp, high-quality images placed near the text they relate to; nearby text helps Google understand the image.
- Add descriptive alt text with the `alt` attribute: a short, descriptive piece of text that explains the relationship between the image and the content.
- For videos, embed the video on a standalone page near relevant text and write descriptive titles and descriptions.

## Promote the website
Promotion can happen through social media, community engagement, online and offline advertising and word of mouth. Word of mouth is one of the most effective and lasting ways. List the URL on business cards and other materials, and send newsletters only with permission. Promotion can be overdone: audiences get fatigued and search engines may see some practices as manipulation.

## Things Google says not to focus on
- Meta keywords: Google Search does not use the keywords meta tag.
- Keyword stuffing (excessively repeating the same words, even in variations) tires users and is against Google's spam policies.
- Keywords in the domain name or URL path have hardly any effect beyond appearing in breadcrumbs. The TLD (.com, .org, .asia) only matters when targeting a specific country, and even then is a low-impact signal. Choose the site name following general marketing best practices.
- Content length: there is no magic word count, minimum or maximum. Writing naturally with varied words gives more chances to match queries.
- Subdomains versus subdirectories: do whatever makes sense for the business.
- PageRank is only one of many ranking signals.
- Duplicate content "penalty": content accessible under several URLs is fine and does not cause a manual action; copying others' content is a different matter.
- Number and order of headings: semantic order is great for screen readers, but out-of-order headings do not matter for Google Search. There is no ideal number of headings; if it feels like too many, it probably is.
- E-E-A-T is not a ranking factor.
