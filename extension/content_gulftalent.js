// GulfTalent Page Capture
// Runs on: gulftalent.com/*
// Passively captures job listings as the user browses search results or job detail pages
// in their normal Chrome session, and enriches missing descriptions via same-origin fetch
// when the user clicks "Send to job feed" in the extension popup.

(() => {
  const captured = new Map(); // canonicalUrl -> { url, title, company, location, description }
  let observer = null;
  let enabled = false;
  let onScroll = null;

  const NON_JOB_SEGMENTS = new Set([
    'search', 'title', 'titles', 'city', 'cities', 'category', 'categories',
    'industry', 'industries', 'company', 'companies', 'employer', 'employers',
    'salary', 'salaries', 'register', 'login', 'apply', 'saved', 'alerts',
  ]);

  const COUNTRY_MAP = {
    'uae': 'UAE',
    'saudi-arabia': 'Saudi Arabia',
    'qatar': 'Qatar',
    'kuwait': 'Kuwait',
    'oman': 'Oman',
    'bahrain': 'Bahrain',
    'egypt': 'Egypt',
    'jordan': 'Jordan',
    'lebanon': 'Lebanon',
    'iraq': 'Iraq',
    'middle-east': 'Middle East',
  };

  function throttle(fn, ms) {
    let last = 0, timer = null;
    return () => {
      const now = Date.now();
      const run = () => { last = Date.now(); timer = null; fn(); };
      if (now - last >= ms) run();
      else if (!timer) timer = setTimeout(run, ms - (now - last));
    };
  }

  function cleanText(s, maxLen = 300) {
    return (s || '').replace(/\s+/g, ' ').trim().slice(0, maxLen);
  }

  function canonicalJobUrl(rawUrl) {
    try {
      const u = new URL(rawUrl, window.location.origin);
      const host = u.hostname.toLowerCase();
      if (host !== 'gulftalent.com' && !host.endsWith('.gulftalent.com')) return null;
      const path = u.pathname.replace(/\/+$/, '');
      const m = path.match(/^(?:\/([a-z-]+))?\/jobs\/([^/]+)$/i);
      if (!m) return null;
      const slug = m[2].toLowerCase();
      if (NON_JOB_SEGMENTS.has(slug) || /^page-\d+$/.test(slug)) return null;
      // GulfTalent job URLs end with a numeric job id (e.g. /uae/jobs/software-qa-engineer-576865)
      if (!/-\d{3,}$/.test(slug)) return null;
      return `https://www.gulftalent.com${path}`;
    } catch {
      return null;
    }
  }

  function countryFromUrl(url) {
    try {
      const path = new URL(url).pathname;
      const m = path.match(/^\/([a-z-]+)\/jobs\//i);
      if (m) return COUNTRY_MAP[m[1].toLowerCase()] || '';
    } catch {}
    return '';
  }

  function htmlToPlainText(html) {
    if (!html) return '';
    const doc = new DOMParser().parseFromString(html, 'text/html');
    doc.querySelectorAll('br').forEach(br => br.replaceWith('\n'));
    doc.querySelectorAll('p, div, li, h1, h2, h3, h4, tr').forEach(el => {
      el.appendChild(doc.createTextNode('\n'));
    });
    return (doc.body ? doc.body.textContent || '' : '')
      .replace(/[ \t]+\n/g, '\n')
      .replace(/\n{3,}/g, '\n\n')
      .trim()
      .slice(0, 18000);
  }

  function collectJsonLdObjects(rootDoc) {
    const out = [];
    const visit = (node) => {
      if (!node || typeof node !== 'object') return;
      if (Array.isArray(node)) { node.forEach(visit); return; }
      out.push(node);
      if (Array.isArray(node['@graph'])) node['@graph'].forEach(visit);
    };
    rootDoc.querySelectorAll('script[type="application/ld+json"]').forEach(s => {
      try { visit(JSON.parse(s.textContent)); } catch {}
    });
    return out;
  }

  function formatLdLocation(jobLoc) {
    if (!jobLoc) return '';
    const list = Array.isArray(jobLoc) ? jobLoc : [jobLoc];
    const parts = [];
    for (const loc of list) {
      if (typeof loc === 'string') { parts.push(loc); continue; }
      const addr = loc && (loc.address || loc);
      if (!addr) continue;
      if (typeof addr === 'string') { parts.push(addr); continue; }
      const segs = [addr.addressLocality, addr.addressRegion, addr.addressCountry]
        .map(v => (typeof v === 'object' && v ? v.name : v))
        .filter(Boolean);
      if (segs.length) parts.push(segs.join(', '));
    }
    return cleanText(parts.filter(Boolean).join(' / '), 200);
  }

  function parseJobFromDocument(doc, pageUrl) {
    const url = canonicalJobUrl(pageUrl);
    if (!url) return null;

    let title = '';
    let company = '';
    let location = '';
    let description = '';

    // 1) schema.org JobPosting JSON-LD (most reliable across layout changes)
    for (const obj of collectJsonLdObjects(doc)) {
      const t = obj['@type'];
      const isJob = t === 'JobPosting' || (Array.isArray(t) && t.includes('JobPosting'));
      if (!isJob) continue;
      if (obj.title && !title) title = cleanText(obj.title, 250);
      if (obj.hiringOrganization && !company) {
        const org = obj.hiringOrganization;
        company = cleanText(typeof org === 'string' ? org : org.name, 180);
      }
      if (obj.jobLocation && !location) location = formatLdLocation(obj.jobLocation);
      if (obj.description && !description) description = htmlToPlainText(obj.description);
    }

    // 2) DOM fallbacks
    if (!title) {
      const h1 = doc.querySelector('h1.panel-title, h1[class*="job"], h1[itemprop="title"], .job-title h1, h1');
      if (h1) title = cleanText(h1.textContent, 250);
    }
    if (!company) {
      const coSels = [
        '[itemprop="hiringOrganization"] [itemprop="name"]',
        '[itemprop="hiringOrganization"]',
        'a[href*="/companies/"]',
        'a[href*="/company/"]',
        '.company-name',
        '.employer-name',
        '[class*="company-name"]',
        '[class*="companyName"]',
        'h2.panel-title',
      ];
      for (const sel of coSels) {
        const el = doc.querySelector(sel);
        const txt = cleanText(el && el.textContent, 180);
        if (txt && txt.toLowerCase() !== 'gulftalent' && txt.toLowerCase() !== title.toLowerCase()) {
          company = txt;
          break;
        }
      }
    }
    if (!location) {
      const locSels = [
        '[itemprop="jobLocation"]',
        '.job-location',
        '[class*="job-location"]',
        '[class*="location"]',
      ];
      for (const sel of locSels) {
        const el = doc.querySelector(sel);
        const txt = cleanText(el && el.textContent, 180);
        if (txt && txt.length >= 2 && txt.length <= 120) { location = txt; break; }
      }
    }
    if (!location) location = countryFromUrl(url);

    if (!description) {
      const descSels = [
        '[itemprop="description"]',
        '.job-description',
        '[class*="job-description"]',
        '[class*="jobDescription"]',
        '#job-description',
        '.panel-body.job-details',
        'article',
        'main',
      ];
      for (const sel of descSels) {
        const el = doc.querySelector(sel);
        const txt = el ? (el.innerText || el.textContent || '').trim() : '';
        if (txt.length > 120) {
          description = txt.replace(/\n{3,}/g, '\n\n').slice(0, 18000);
          break;
        }
      }
    }

    if (!title) return null;
    return { url, title, company, location, description };
  }

  function extractCardJob(linkEl) {
    const url = canonicalJobUrl(linkEl.href);
    if (!url) return null;

    const title = cleanText(linkEl.getAttribute('title') || linkEl.textContent, 250);
    if (!title || title.length < 3 || /^(view|apply|details|read more|see job)$/i.test(title)) {
      return null;
    }

    const card = linkEl.closest(
      'tr, li, article, .job-item, .job-card, .list-group-item, .search-result, [class*="job-list"], [class*="job-row"], .panel'
    ) || linkEl.parentElement;

    let company = '';
    let location = '';

    if (card) {
      const coEl = card.querySelector(
        'a[href*="/companies/"], a[href*="/company/"], [itemprop="hiringOrganization"], .company-name, .company, .employer-name, [class*="company"]'
      );
      if (coEl && !coEl.contains(linkEl)) {
        const txt = cleanText(coEl.textContent, 180);
        if (txt && txt.toLowerCase() !== title.toLowerCase() && txt.toLowerCase() !== 'gulftalent') {
          company = txt;
        }
      }

      const locEl = card.querySelector(
        '[itemprop="jobLocation"], .job-location, .location, [class*="location"], td.col-location'
      );
      if (locEl && !locEl.contains(linkEl)) {
        const txt = cleanText(locEl.textContent, 160);
        if (txt && txt.toLowerCase() !== title.toLowerCase()) location = txt;
      }

      // Table-row layout fallback: GulfTalent search tables often put Title+Company in col 1 and Location in col 2
      if (card.tagName === 'TR') {
        const cells = Array.from(card.querySelectorAll('td'));
        if (!company && cells[0]) {
          const lines = (cells[0].innerText || '').split('\n').map(s => s.trim()).filter(Boolean);
          const second = lines.find(l => l.toLowerCase() !== title.toLowerCase() && l.length > 1 && l.length < 120);
          if (second) company = second;
        }
        if (!location && cells.length >= 2) {
          const txt = cleanText(cells[1].textContent, 120);
          if (txt && !/^\d+\s*(day|hour|min|week|month)/i.test(txt)) location = txt;
        }
      }
    }

    if (!location) location = countryFromUrl(url);
    return { url, title, company, location, description: '' };
  }

  function mergeJob(job) {
    if (!job || !job.url || !job.title) return false;
    const prev = captured.get(job.url);
    if (!prev) {
      captured.set(job.url, job);
      return true;
    }
    let changed = false;
    const next = { ...prev };
    if (job.company && !prev.company) { next.company = job.company; changed = true; }
    if (job.location && (!prev.location || job.location.length > prev.location.length)) {
      next.location = job.location; changed = true;
    }
    if (job.description && job.description.length > (prev.description || '').length) {
      next.description = job.description; changed = true;
    }
    if (job.title && job.title.length > prev.title.length && !prev.description) {
      next.title = job.title; changed = true;
    }
    if (changed) captured.set(job.url, next);
    return changed;
  }

  function scan() {
    let changed = 0;

    // 1) If we are currently viewing a job detail page, capture its full metadata + description
    const detailJob = parseJobFromDocument(document, window.location.href);
    if (detailJob && mergeJob(detailJob)) changed++;

    // 2) Scan listing/search cards for job links
    document.querySelectorAll('a[href*="/jobs/"]').forEach(a => {
      const cardJob = extractCardJob(a);
      if (cardJob && mergeJob(cardJob)) changed++;
    });

    if (changed > 0) {
      chrome.runtime.sendMessage({
        type: 'gulftalent_jobs',
        jobs: Array.from(captured.values()),
      });
    }
  }

  async function enrichMissing(urls) {
    const enriched = [];
    const cap = Math.min(urls.length, 25);
    for (let i = 0; i < cap; i++) {
      const url = urls[i];
      if (!canonicalJobUrl(url)) continue;
      try {
        const resp = await fetch(url, { credentials: 'include' });
        if (!resp.ok) break; // stop gently on 403/429/challenge
        const html = await resp.text();
        if (html.includes('challenges.cloudflare.com') || html.includes('<title>Just a moment...</title>')) {
          break;
        }
        const doc = new DOMParser().parseFromString(html, 'text/html');
        const parsed = parseJobFromDocument(doc, url);
        if (parsed) {
          mergeJob(parsed);
          enriched.push(parsed);
        }
      } catch {
        break;
      }
      if (i + 1 < cap) {
        await new Promise(r => setTimeout(r, 350));
      }
    }
    return enriched;
  }

  const scheduleScan = throttle(scan, 350);

  function startCapturing() {
    if (observer) return;
    scan();
    observer = new MutationObserver(scheduleScan);
    observer.observe(document.body, { childList: true, subtree: true });
    onScroll = throttle(scan, 400);
    window.addEventListener('scroll', onScroll, true);
  }

  function stopCapturing() {
    if (observer) { observer.disconnect(); observer = null; }
    if (onScroll) { window.removeEventListener('scroll', onScroll, true); onScroll = null; }
  }

  function checkEnabled() {
    chrome.storage.sync.get('gulftalentCapture', (data) => {
      // Enabled by default so browsing GulfTalent captures jobs immediately; toggleable in popup
      const shouldBeEnabled = data.gulftalentCapture !== false;
      if (shouldBeEnabled && !enabled) { enabled = true; startCapturing(); }
      else if (!shouldBeEnabled && enabled) { enabled = false; stopCapturing(); }
    });
  }

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === 'sync' && changes.gulftalentCapture) checkEnabled();
  });

  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
    if (msg.type === 'gulftalent_clear_jobs') {
      captured.clear();
      sendResponse({ ok: true });
      return;
    }
    if (msg.type === 'gulftalent_enrich') {
      const urls = Array.isArray(msg.urls) ? msg.urls : [];
      enrichMissing(urls).then(jobs => sendResponse({ jobs })).catch(() => sendResponse({ jobs: [] }));
      return true; // async response
    }
  });

  checkEnabled();
})();
