/* Read an article already rendered in the user's browser. No snippet fallback. */
function extractBlogBody(doc = document) {
  const source = doc.querySelector('.se-main-container, #postViewArea');
  if (!source) return {body: null, body_status: 'failed', reason: 'article_not_found'};
  const clone = source.cloneNode(true);
  clone.querySelectorAll('script,style,nav,aside,form,button,iframe,.se-module-ad,.adpost_area,.comment_area,.se-oglink,.se-map,.se-video,.se-sticker,.se-module-oglink,.se-placesMap,.se-material,.se-file,.se-code-script,.se-section-oembed,noscript').forEach(n => n.remove());
  const text = [...clone.querySelectorAll('p,.se-text-paragraph')].map(n => n.textContent.trim()).filter(Boolean).join('\n') || clone.textContent.trim();
  const body = text.replace(/[\t ]+/g, ' ').trim();
  if (!body) return {body: null, body_status: 'failed', reason: 'empty_article'};
  if (body.length < 40) return {body, body_status: 'partial', reason: 'body_too_short'};
  if (body.length > 90000) return {body: body.slice(0, 90000), body_status: 'partial', reason: 'body_truncated'};
  return {body, body_status: 'complete', reason: 'body_extracted'};
}
if (typeof module !== 'undefined') module.exports = {extractBlogBody};

// Only semantic article content is accepted; a search snippet or entire page is never a fallback.
function extractArticleBody(doc = document) {
  if (doc.querySelector('.se-main-container, #postViewArea')) return extractBlogBody(doc);
  const source = doc.querySelector('article, [role="article"], main, [role="main"]');
  if (!source) return {body: null, body_status: 'failed', reason: 'unsupported_article'};
  const clone = source.cloneNode(true);
  clone.querySelectorAll('script,style,noscript,nav,header,footer,aside,form,button,iframe,dialog,[role="navigation"],[role="banner"],[role="complementary"],[role="dialog"],.ad,.ads,.advertisement,.comments,#comments,[id*="cookie"],[class*="cookie"],[class*="comment"],[data-ad-slot]').forEach(n => n.remove());
  const paragraphs = [...clone.querySelectorAll('p,h1,h2,h3,li,pre')].filter(n => !n.parentElement?.closest('li, pre')).map(n => n.textContent.trim()).filter(Boolean);
  const body = paragraphs.join('\n').replace(/[\t ]+/g, ' ').trim();
  if (!body) return {body: null, body_status: 'failed', reason: 'empty_article'};
  if (body.length < 200) return {body, body_status: 'partial', reason: 'body_too_short'};
  if (body.length > 90000) return {body: body.slice(0, 90000), body_status: 'partial', reason: 'body_truncated'};
  return {body, body_status: 'complete', reason: 'body_extracted'};
}
