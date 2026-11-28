---
title: YouTube upload encoding settings and custom thumbnails
source: YouTube Help (Google)
url: https://support.google.com/youtube/answer/1722171
license: Copyright Google, paraphrased with attribution
kind: paraphrase
lang: en
retrieved: 2026-11-28
topic: YouTube, video specs, thumbnails
---
Paraphrased from two YouTube Help pages read on the retrieval date: "YouTube recommended upload encoding settings" (https://support.google.com/youtube/answer/1722171) and "Add custom thumbnails on YouTube" (https://support.google.com/youtube/answer/72431). Older guides quote 1280 x 720 thumbnails with a 2 MB limit; the current help page says otherwise, as below. Specs change, so confirm in the originals.

# YouTube: upload encoding and thumbnails

## Recommended upload encoding
- Container MP4, with no edit lists (or the video might not be processed correctly) and the moov atom at the front of the file (fast start).
- Audio: AAC-LC, Opus or Eclipsa Audio; stereo (or stereo plus 5.1); 48 kHz sample rate. Recommended audio bitrates: mono 128 kbps, stereo 384 kbps, 5.1 512 kbps.
- Video: H.264, progressive scan (no interlacing), High Profile, 2 consecutive B-frames, closed GOP with a GOP of half the frame rate, CABAC, variable bitrate (no bitrate limit is required), chroma subsampling 4:2:0.
- Frame rate: encode and upload at the frame rate the content was recorded in (common rates 24, 25, 30, 48, 50, 60 fps). Deinterlace interlaced content before uploading, for example 1080i60 to 1080p30.
- Recommended SDR video bitrates, standard frame rate (24, 25, 30) and high frame rate (48, 50, 60): 2160p (4K) 35 to 45 Mbps and 53 to 68; 1440p 16 and 24 Mbps; 1080p 8 and 12 Mbps; 720p 5 and 7.5 Mbps; 480p 2.5 and 4 Mbps; 360p 1 and 1.5 Mbps. HDR uploads have higher recommendations (for example 1080p 10 Mbps and 15 Mbps) and are not supported at 480p and 360p.
- Aspect ratio: 16:9 is the standard on computers; vertical or square uploads are adapted automatically by the player.
- Color space for SDR uploads: BT.709. YouTube converts unsupported color spaces to BT.709 and full color range to limited range, and does not recommend the RGB color matrix.
- To view 4K uploads in 4K, a browser or device that supports VP9 is needed.

## Custom thumbnails
- Custom video and Shorts thumbnails are available to verified accounts; they can also be chosen from auto-generated suggestions. They must follow the Community Guidelines: thumbnails with nudity or sexually provocative content, hate speech, violence or harmful or dangerous content can be rejected and earn a strike, and repeat offenses can remove custom thumbnail privileges for 30 days or lead to account termination.
- Upload the image as large as possible: recommended resolution 3840 x 2160 pixels for videos and 2160 x 3840 for Shorts, with a minimum width of 640 pixels for videos and a minimum height of 640 pixels for Shorts. Use JPG or PNG.
- File size limits: on mobile 50 MB for video thumbnails (10 MB for podcasts); on desktop 50 MB for video, Shorts and podcast thumbnails.
- Aspect ratios: 16:9 for videos, 9:16 for Shorts, 1:1 for podcast playlists. Vertical videos with a 16:9 custom thumbnail are replaced on the home, explore and subscription pages by an auto-generated 4:5 thumbnail; the custom one still appears in the watch feed, watch history and non-mobile platforms.
- There is a daily limit of custom thumbnail uploads per channel, which varies by country or region and channel history.
