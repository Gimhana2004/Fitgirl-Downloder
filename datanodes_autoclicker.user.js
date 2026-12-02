// ==UserScript==
// @name         FitGirl FuckingFast In-Browser Link Extractor
// @namespace    https://fitgirl-repacks.site/
// @version      1.3.0
// @description  Adds an extractor beside FuckingFast links and resolves direct URLs inside the already-open browser.
// @license MIT
// @author       Ziladus
// @match        https://fitgirl-repacks.site/*
// @match        https://www.fitgirl-repacks.site/*
// @match        https://fuckingfast.co/*
// @match        https://www.fuckingfast.co/*
// @grant        GM_setValue
// @grant        GM_deleteValue
// @grant        GM_addValueChangeListener
// @grant        GM_removeValueChangeListener
// @grant        GM_setClipboard
// @grant        unsafeWindow
// @run-at       document-start
// ==/UserScript==
 
(() => {
    'use strict';
 
    const SCRIPT_PREFIX = '__FF_IN_BROWSER_EXTRACTOR__:';
    const RESULT_KEY_PREFIX = 'ff-in-browser-result:';
    const PANEL_ID = 'ff-in-browser-extractor-panel';
    const WORKER_TIMEOUT_MS = 45_000;
    const REQUEST_TIMEOUT_MS = 9_000;
    const RATE_LIMIT_FALLBACK_DELAYS_MS = [1_000, 5_000, 10_000];
    const RATE_LIMIT_MAX_SERVER_DELAY_MS = 5 * 60_000;
    const RATE_LIMIT_MAX_RETRIES = RATE_LIMIT_FALLBACK_DELAYS_MS.length;
    const HTMX_METHODS = ['get', 'post', 'put', 'patch', 'delete'];
    const STRONG_REDIRECT_EVIDENCE = new Set([
        'hx-redirect',
        'hx-location',
        'location',
        'native-redirect',
    ]);
 
    const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
 
    function getPageWindow() {
        try {
            return unsafeWindow || window;
        } catch {
            return window;
        }
    }
 
    function normaliseHttpUrl(value, base = location.href) {
        if (!value || typeof value !== 'string') return null;
 
        try {
            const url = new URL(value.trim(), base);
            if (url.protocol !== 'https:') return null;
            if (url.username || url.password) return null;
            return url;
        } catch {
            return null;
        }
    }
 
    function canonicalHost(hostname) {
        return String(hostname || '').toLowerCase().replace(/^www\./, '');
    }
 
    function isFuckingFastHost(hostname) {
        return canonicalHost(hostname) === 'fuckingfast.co';
    }
 
    function isFuckingFastPageUrl(value) {
        const url = normaliseHttpUrl(value);
        return Boolean(url && isFuckingFastHost(url.hostname));
    }
 
    function isKnownDirectDownloadUrl(value) {
        const url = normaliseHttpUrl(value);
        if (!url) return false;
 
        const host = canonicalHost(url.hostname);
        return (
            (host === 'fuckingfast.co' || host.endsWith('.fuckingfast.co')) &&
            /^\/dl(?:\/|$)/i.test(url.pathname)
        );
    }
 
    function isClearlyPageOrActionUrl(url) {
        if (!isFuckingFastHost(url.hostname)) return false;
 
        return (
            /^\/cdn-cgi(?:\/|$)/i.test(url.pathname) ||
            /^\/f\/[^/]+\/go\/?$/i.test(url.pathname) ||
            /^\/[a-z0-9_-]{6,80}\/?$/i.test(url.pathname)
        );
    }
 
    function isAcceptableDirectUrl(value, sourceUrl, evidence = 'weak') {
        const candidate = normaliseHttpUrl(value, sourceUrl || location.href);
        if (!candidate) return false;
 
        const source = normaliseHttpUrl(sourceUrl || location.href);
        if (source && candidate.href === source.href) return false;
        if (isKnownDirectDownloadUrl(candidate.href)) return true;
 
        const pathAndQuery = `${candidate.pathname}${candidate.search}`;
        const hasDownloadHint = /(?:^|[\/_?&=.-])(dl|download|file|attachment)(?:[\/_?&=.-]|$)/i.test(pathAndQuery);
        const hasFileExtension = /\.(?:7z|bin|exe|iso|msi|rar|tar|zip)(?:$|[?#])/i.test(candidate.href);
 
        if (STRONG_REDIRECT_EVIDENCE.has(evidence)) {
            if (isClearlyPageOrActionUrl(candidate)) return false;
            if (!source || candidate.origin !== source.origin) return true;
            return hasDownloadHint || hasFileExtension || !isClearlyPageOrActionUrl(candidate);
        }
 
        return hasDownloadHint || hasFileExtension;
    }
 
    function unwrapHtmxLocation(value) {
        if (!value) return '';
        const trimmed = String(value).trim();
 
        if (trimmed.startsWith('{')) {
            try {
                const parsed = JSON.parse(trimmed);
                return typeof parsed?.path === 'string' ? parsed.path : '';
            } catch {
                return '';
            }
        }
 
        return trimmed;
    }
 
    function readResponseHeader(responseLike, name) {
        try {
            if (responseLike?.headers && typeof responseLike.headers.get === 'function') {
                return responseLike.headers.get(name) || '';
            }
            if (typeof responseLike?.getResponseHeader === 'function') {
                return responseLike.getResponseHeader(name) || '';
            }
        } catch {
            // Some cross-realm response objects may reject a header read.
        }
        return '';
    }
 
    function inspectRedirectHeaders(responseLike, sourceUrl) {
        const headerSpecs = [
            ['HX-Redirect', 'hx-redirect'],
            ['HX-Location', 'hx-location'],
            ['Location', 'location'],
        ];
 
        for (const [headerName, evidence] of headerSpecs) {
            let rawValue = readResponseHeader(responseLike, headerName);
            if (!rawValue) continue;
            if (headerName.toLowerCase() === 'hx-location') rawValue = unwrapHtmxLocation(rawValue);
 
            const candidate = normaliseHttpUrl(rawValue, sourceUrl);
            if (candidate && isAcceptableDirectUrl(candidate.href, sourceUrl, evidence)) {
                return {
                    directUrl: candidate.href,
                    evidence,
                    headerName,
                };
            }
 
            return {
                directUrl: '',
                evidence,
                headerName,
                rejectedRedirect: rawValue,
            };
        }
 
        return null;
    }
 
    function collectUrlStrings(value, output, depth = 0) {
        if (depth > 5 || value == null) return;
 
        if (typeof value === 'string') {
            output.push(value);
            return;
        }
 
        if (Array.isArray(value)) {
            for (const item of value) collectUrlStrings(item, output, depth + 1);
            return;
        }
 
        if (typeof value === 'object') {
            for (const item of Object.values(value)) collectUrlStrings(item, output, depth + 1);
        }
    }
 
    function extractDirectUrlFromText(text, sourceUrl) {
        if (!text || typeof text !== 'string') return '';
 
        const candidates = [];
 
        try {
            const parsed = JSON.parse(text);
            collectUrlStrings(parsed, candidates);
        } catch {
            // Plain text and HTML are expected most of the time.
        }
 
        const scriptPatterns = [
            /window\.open\(\s*["']([^"']+)["']/gi,
            /(?:window\.)?location(?:\.href)?\s*=\s*["']([^"']+)["']/gi,
        ];
 
        for (const pattern of scriptPatterns) {
            for (const match of text.matchAll(pattern)) candidates.push(match[1]);
        }
 
        for (const match of text.matchAll(/https:\/\/[^\s"'<>\\]+/gi)) {
            candidates.push(match[0].replace(/&amp;/gi, '&').replace(/[),.;]+$/, ''));
        }
 
        for (const value of candidates) {
            const url = normaliseHttpUrl(value, sourceUrl);
            if (!url) continue;
            if (isKnownDirectDownloadUrl(url.href)) return url.href;
            if (isAcceptableDirectUrl(url.href, sourceUrl, 'body')) return url.href;
        }
 
        return '';
    }
 
    function getResponseText(responseLike) {
        try {
            if (typeof responseLike?.responseText === 'string') return responseLike.responseText;
            if (typeof responseLike?.response === 'string') return responseLike.response;
        } catch {
            // Cross-realm access can fail in hardened browser configurations.
        }
        return '';
    }
 
    function getResponseStatus(responseLike) {
        const value = Number(responseLike?.status);
        return Number.isFinite(value) ? value : 0;
    }
 
    function parseRetryAfterMs(responseLike) {
        const retryAfter = readResponseHeader(responseLike, 'Retry-After').trim();
        if (retryAfter) {
            const seconds = Number(retryAfter);
            if (Number.isFinite(seconds) && seconds >= 0) {
                return Math.min(RATE_LIMIT_MAX_SERVER_DELAY_MS, Math.ceil(seconds * 1_000));
            }
 
            const retryDate = Date.parse(retryAfter);
            if (Number.isFinite(retryDate)) {
                return Math.min(RATE_LIMIT_MAX_SERVER_DELAY_MS, Math.max(0, retryDate - Date.now()));
            }
        }
 
        const xRateLimitReset = Number(readResponseHeader(responseLike, 'X-RateLimit-Reset'));
        if (Number.isFinite(xRateLimitReset) && xRateLimitReset > 0) {
            const resetMs = xRateLimitReset > 10_000_000_000
                ? xRateLimitReset
                : xRateLimitReset * 1_000;
            return Math.min(RATE_LIMIT_MAX_SERVER_DELAY_MS, Math.max(0, resetMs - Date.now()));
        }
 
        const rateLimitReset = Number(readResponseHeader(responseLike, 'RateLimit-Reset'));
        if (Number.isFinite(rateLimitReset) && rateLimitReset >= 0) {
            // The standardized field is a delay in seconds, although some services use an epoch.
            const delayMs = rateLimitReset > 10_000_000
                ? Math.max(0, rateLimitReset * 1_000 - Date.now())
                : rateLimitReset * 1_000;
            return Math.min(RATE_LIMIT_MAX_SERVER_DELAY_MS, Math.ceil(delayMs));
        }
 
        return 0;
    }
 
    function isRateLimitedResponse(status, retryAfterMs = 0, responseText = '') {
        if (status === 429) return true;
        if (retryAfterMs > 0 && [403, 429, 503].includes(status)) return true;
        return /(?:too many requests|rate[ -]?limit(?:ed|ing)?|retry later|slow down)/i.test(responseText || '');
    }
 
    function calculateRateLimitDelay(retryNumber, serverDelayMs = 0) {
        if (serverDelayMs > 0) {
            // Honor an explicit server delay exactly, subject only to the safety cap.
            return Math.min(RATE_LIMIT_MAX_SERVER_DELAY_MS, Math.ceil(serverDelayMs));
        }
 
        return RATE_LIMIT_FALLBACK_DELAYS_MS[retryNumber - 1] ?? 0;
    }
 
    function resultKey(jobId) {
        return `${RESULT_KEY_PREFIX}${jobId}`;
    }
 
    function publishWorkerResult(jobId, payload) {
        GM_setValue(resultKey(jobId), {
            ...payload,
            jobId,
            timestamp: Date.now(),
        });
    }
 
    function readWorkerContext() {
        let name = '';
        try {
            name = getPageWindow().name || window.name || '';
        } catch {
            name = window.name || '';
        }
 
        if (!name.startsWith(SCRIPT_PREFIX)) return null;
 
        try {
            const context = JSON.parse(name.slice(SCRIPT_PREFIX.length));
            if (!context || !/^[a-z0-9-]{8,100}$/i.test(context.jobId || '')) return null;
            if (!isFuckingFastPageUrl(context.sourceUrl || location.href)) return null;
            return context;
        } catch {
            return null;
        }
    }
 
    function getHtmxDescriptor(element) {
        if (!(element instanceof Element)) return null;
 
        for (const method of HTMX_METHODS) {
            const endpoint = element.getAttribute(`hx-${method}`) || element.getAttribute(`data-hx-${method}`);
            if (endpoint) {
                return {
                    element,
                    method: method.toUpperCase(),
                    endpoint,
                    kind: 'htmx',
                };
            }
        }
 
        return null;
    }
 
    function scoreDownloadAction(element, descriptor) {
        const text = `${element.textContent || ''} ${element.getAttribute('aria-label') || ''} ${element.getAttribute('title') || ''}`.toLowerCase();
        const classes = String(element.className || '').toLowerCase();
        const endpoint = String(descriptor?.endpoint || '').toLowerCase();
        let score = 0;
 
        if (/\bdownload\b/.test(text)) score += 120;
        if (/\b(get|start)\b.*\b(file|download)\b/.test(text)) score += 60;
        if (/download|link-button|gay-button/.test(classes)) score += 45;
        if (/\/(go|download|dl)(?:\/|$|\?)/.test(endpoint)) score += 30;
        if ((element.getAttribute('hx-swap') || element.getAttribute('data-hx-swap') || '').toLowerCase() === 'none') score += 15;
        if (element.matches('a, button, input[type="button"], input[type="submit"]')) score += 5;
 
        return score;
    }
 
    function findDownloadAction() {
        const selector = HTMX_METHODS
            .flatMap((method) => [`[hx-${method}]`, `[data-hx-${method}]`])
            .join(',');
        const actions = [];
 
        for (const element of document.querySelectorAll(selector)) {
            const descriptor = getHtmxDescriptor(element);
            if (!descriptor) continue;
            actions.push({
                ...descriptor,
                score: scoreDownloadAction(element, descriptor),
            });
        }
 
        actions.sort((a, b) => b.score - a.score);
        return actions[0] || null;
    }
 
    function formValuesFor(element) {
        const params = new URLSearchParams();
        const form = element.form || element.closest?.('form');
 
        if (form) {
            try {
                for (const [name, value] of new FormData(form).entries()) {
                    if (typeof value === 'string') params.append(name, value);
                }
            } catch {
                // Ignore malformed or inaccessible form controls.
            }
        }
 
        const name = element.getAttribute?.('name');
        const value = element.getAttribute?.('value');
        if (name && value != null && !params.has(name)) params.append(name, value);
        return params;
    }
 
    async function issueDerivedRequest(descriptor, sourceUrl) {
        const requestUrl = new URL(descriptor.endpoint, location.href);
        const params = formValuesFor(descriptor.element);
        const methodUsesQuery = descriptor.method === 'GET' || descriptor.method === 'DELETE';
 
        if (methodUsesQuery) {
            for (const [name, value] of params.entries()) requestUrl.searchParams.append(name, value);
        }
 
        const headers = {
            'HX-Request': 'true',
            'HX-Current-URL': location.href,
        };
        const triggerId = descriptor.element.id;
        const triggerName = descriptor.element.getAttribute('name');
        if (triggerId) headers['HX-Trigger'] = triggerId;
        if (triggerName) headers['HX-Trigger-Name'] = triggerName;
 
        let body;
        if (!methodUsesQuery) {
            headers['Content-Type'] = 'application/x-www-form-urlencoded;charset=UTF-8';
            body = params.toString();
        }
 
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
 
        try {
            const response = await fetch(requestUrl.href, {
                method: descriptor.method,
                credentials: 'include',
                cache: 'no-store',
                redirect: 'manual',
                headers,
                body,
                signal: controller.signal,
            });
 
            const redirect = inspectRedirectHeaders(response, sourceUrl);
            if (redirect?.directUrl) {
                return {
                    ok: true,
                    directUrl: redirect.directUrl,
                    evidence: redirect.evidence,
                    strategy: 'derived-request',
                    status: response.status,
                };
            }
 
            const responseText = await response.text().catch(() => '');
            const retryAfterMs = parseRetryAfterMs(response);
            const rateLimited = isRateLimitedResponse(response.status, retryAfterMs, responseText);
            const bodyUrl = extractDirectUrlFromText(responseText, sourceUrl);
            if (bodyUrl) {
                return {
                    ok: true,
                    directUrl: bodyUrl,
                    evidence: 'body',
                    strategy: 'derived-request',
                    status: response.status,
                };
            }
 
            return {
                ok: false,
                status: response.status,
                rateLimited,
                retryAfterMs,
                error: rateLimited
                    ? `Rate limited by FuckingFast (HTTP ${response.status || 'unknown'}).`
                    : redirect?.rejectedRedirect
                        ? `The endpoint returned an unrecognized redirect: ${redirect.rejectedRedirect}`
                        : `The endpoint returned HTTP ${response.status} without a usable direct URL.`,
            };
        } catch (error) {
            return {
                ok: false,
                status: 0,
                error: error instanceof Error ? error.message : String(error),
            };
        } finally {
            clearTimeout(timer);
        }
    }
 
    function makeCaptureRuntime(context) {
        const runtime = {
            context,
            done: false,
            active: null,
            lastStatus: 0,
            lastError: '',
            lastRetryAfterMs: 0,
        };
 
        runtime.complete = (payload) => {
            if (runtime.done) return;
            runtime.done = true;
            runtime.active?.resolve?.({ kind: 'direct', payload });
            publishWorkerResult(context.jobId, payload);
        };
 
        runtime.beginCapture = (descriptor) => {
            let resolve;
            const responsePromise = new Promise((promiseResolve) => {
                resolve = promiseResolve;
            });
 
            runtime.active = {
                descriptor,
                responseSeen: false,
                resolve,
                responsePromise,
            };
            return runtime.active;
        };
 
        runtime.endCapture = (capture) => {
            if (runtime.active === capture) runtime.active = null;
        };
 
        return runtime;
    }
 
    function captureMatches(active, detail) {
        if (!active) return false;
        const source = detail?.requestConfig?.elt || detail?.elt || detail?.ctx?.request?.sourceElement || detail?.ctx?.sourceElement;
        if (!source) return true;
        return source === active.descriptor.element;
    }
 
    function inspectObservedResponse(runtime, responseLike, event, eventName) {
        const active = runtime.active;
        if (!active || runtime.done) return;
 
        active.responseSeen = true;
        const status = getResponseStatus(responseLike);
        const responseText = getResponseText(responseLike);
        const retryAfterMs = parseRetryAfterMs(responseLike);
        const rateLimited = isRateLimitedResponse(status, retryAfterMs, responseText);
        runtime.lastStatus = status;
        runtime.lastRetryAfterMs = retryAfterMs;
 
        const redirect = inspectRedirectHeaders(responseLike, runtime.context.sourceUrl);
        if (redirect) {
            // Stop htmx before it follows HX-Redirect/HX-Location or changes this worker frame.
            event.preventDefault();
        }
 
        if (redirect?.directUrl) {
            runtime.complete({
                ok: true,
                directUrl: redirect.directUrl,
                evidence: redirect.evidence,
                strategy: eventName,
                status,
            });
            return;
        }
 
        const bodyUrl = extractDirectUrlFromText(responseText, runtime.context.sourceUrl);
        if (bodyUrl) {
            event.preventDefault();
            runtime.complete({
                ok: true,
                directUrl: bodyUrl,
                evidence: 'body',
                strategy: eventName,
                status,
            });
            return;
        }
 
        runtime.lastError = rateLimited
            ? `Rate limited by FuckingFast (HTTP ${status || 'unknown'}).`
            : redirect?.rejectedRedirect
                ? `The site returned an unrecognized redirect: ${redirect.rejectedRedirect}`
                : `The site-owned request returned HTTP ${status || 'unknown'} without a usable URL.`;
        active.resolve({ kind: 'response', status, redirect, rateLimited, retryAfterMs });
    }
 
    function installHtmxObservers(runtime) {
        document.addEventListener('htmx:beforeOnLoad', (event) => {
            if (!captureMatches(runtime.active, event.detail)) return;
            inspectObservedResponse(runtime, event.detail?.xhr, event, 'site-htmx');
        }, true);
 
        // htmx 4 uses a fetch-based response object and renamed lifecycle events.
        document.addEventListener('htmx:before:response', (event) => {
            if (!captureMatches(runtime.active, event.detail)) return;
            const response = event.detail?.ctx?.response?.raw || event.detail?.response?.raw || event.detail?.response;
            inspectObservedResponse(runtime, response, event, 'site-htmx-v4');
        }, true);
    }
 
    async function issueThroughSiteHtmx(runtime, descriptor) {
        const capture = runtime.beginCapture(descriptor);
        const pageWindow = getPageWindow();
        let invocationError = '';
 
        try {
            if (pageWindow.htmx && typeof pageWindow.htmx.ajax === 'function') {
                try {
                    const requestPromise = pageWindow.htmx.ajax(descriptor.method, descriptor.endpoint, {
                        source: descriptor.element,
                    });
                    Promise.resolve(requestPromise).catch(() => {});
                } catch (error) {
                    invocationError = error instanceof Error ? error.message : String(error);
                }
            } else {
                invocationError = 'The page htmx API is not available.';
            }
 
            if (invocationError) {
                // Native click is a secondary path. Clearing the current page's one-shot
                // ad variable prevents the hidden worker from opening an unrelated tab.
                try {
                    if ('dynamic' in pageWindow) pageWindow.dynamic = '';
                    descriptor.element.click();
                    invocationError = '';
                } catch (error) {
                    invocationError = error instanceof Error ? error.message : String(error);
                }
            }
 
            const outcome = await Promise.race([
                capture.responsePromise,
                sleep(REQUEST_TIMEOUT_MS).then(() => ({ kind: 'timeout' })),
            ]);
 
            if (runtime.done) return { ok: true };
            if (outcome.kind === 'response') {
                return {
                    ok: false,
                    observed: true,
                    status: outcome.status,
                    rateLimited: outcome.rateLimited,
                    retryAfterMs: outcome.retryAfterMs,
                    error: runtime.lastError,
                };
            }
 
            return {
                ok: false,
                observed: capture.responseSeen,
                status: runtime.lastStatus,
                rateLimited: isRateLimitedResponse(runtime.lastStatus, runtime.lastRetryAfterMs),
                retryAfterMs: runtime.lastRetryAfterMs,
                error: invocationError || 'The site-owned request did not produce an observable response.',
            };
        } finally {
            runtime.endCapture(capture);
        }
    }
 
    async function waitForPageReadiness(deadline) {
        while (Date.now() < deadline) {
            const html = document.documentElement?.outerHTML || '';
            const legacyUrl = extractDirectUrlFromText(html, location.href);
            if (legacyUrl && isKnownDirectDownloadUrl(legacyUrl)) {
                return { legacyUrl };
            }
 
            const action = findDownloadAction();
            if (action && document.readyState === 'complete') {
                return { action };
            }
 
            await sleep(100);
        }
 
        return {};
    }
 
    async function runFuckingFastWorker(runtime) {
        const deadline = Date.now() + WORKER_TIMEOUT_MS - 1_500;
        let lastError = 'The FuckingFast page did not become ready.';
        let action = null;
 
        while (Date.now() < deadline && !runtime.done) {
            const readiness = await waitForPageReadiness(Math.min(deadline, Date.now() + 5_000));
 
            if (readiness.legacyUrl) {
                runtime.complete({
                    ok: true,
                    directUrl: readiness.legacyUrl,
                    evidence: 'legacy',
                    strategy: 'legacy-page',
                });
                return;
            }
 
            action = readiness.action || findDownloadAction();
            if (!action) {
                const html = document.documentElement?.outerHTML || '';
                if (/just a moment|checking your browser|challenge-platform|cf-chl/i.test(`${document.title}\n${html}`)) {
                    lastError = 'Waiting for the browser check to finish.';
                } else {
                    lastError = 'No download action was found on the page.';
                }
                await sleep(750);
                continue;
            }
 
            const siteResult = await issueThroughSiteHtmx(runtime, action);
            if (runtime.done) return;
 
            if (siteResult.observed) {
                lastError = siteResult.error || lastError;
                if (siteResult.rateLimited) {
                    runtime.complete({
                        ok: false,
                        rateLimited: true,
                        retryAfterMs: siteResult.retryAfterMs || 0,
                        status: siteResult.status,
                        error: lastError,
                    });
                    return;
                }
                if (![401, 403, 503].includes(siteResult.status)) break;
                await sleep(1_000);
                continue;
            }
 
            const derivedResult = await issueDerivedRequest(action, runtime.context.sourceUrl);
            if (derivedResult.ok) {
                runtime.complete(derivedResult);
                return;
            }
 
            lastError = derivedResult.error || siteResult.error || lastError;
            runtime.lastStatus = derivedResult.status || siteResult.status || 0;
 
            if (derivedResult.rateLimited) {
                runtime.complete({
                    ...derivedResult,
                    ok: false,
                    rateLimited: true,
                });
                return;
            }
 
            if (![401, 403, 503].includes(runtime.lastStatus)) break;
            await sleep(1_000);
        }
 
        runtime.complete({
            ok: false,
            status: runtime.lastStatus,
            error: `${lastError} Open one FuckingFast link normally in this browser, complete any visible browser check, close it, and retry.`,
        });
    }
 
    const workerContext = readWorkerContext();
    if (isFuckingFastHost(location.hostname)) {
        if (workerContext) {
            const runtime = makeCaptureRuntime(workerContext);
            installHtmxObservers(runtime);
            runFuckingFastWorker(runtime).catch((error) => {
                runtime.complete({
                    ok: false,
                    error: error instanceof Error ? error.message : String(error),
                });
            });
        }
        return;
    }
 
    function findFuckingFastLinks() {
        const seen = new Set();
        const links = [];
 
        for (const anchor of document.querySelectorAll('a[href]')) {
            if (!isFuckingFastPageUrl(anchor.href)) continue;
 
            const url = new URL(anchor.href);
            const identity = `${url.origin}${url.pathname}${url.search}${url.hash}`;
            if (seen.has(identity)) continue;
            seen.add(identity);
 
            let filename = '';
            if (url.hash.length > 1) {
                try {
                    filename = decodeURIComponent(url.hash.slice(1));
                } catch {
                    filename = url.hash.slice(1);
                }
            }
 
            filename = filename || anchor.textContent.trim() || url.pathname.split('/').filter(Boolean).pop() || url.href;
            links.push({ url: url.href, filename, anchor });
        }
 
        return links;
    }
 
    function makeJobId(index) {
        const random = typeof crypto?.randomUUID === 'function'
            ? crypto.randomUUID()
            : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
        return `${index}-${random}`.replace(/[^a-z0-9-]/gi, '-');
    }
 
    function resolveInHiddenFrame(item, index, onWorkerReady) {
        const jobId = makeJobId(index);
        const key = resultKey(jobId);
 
        return new Promise((resolve) => {
            let settled = false;
            let iframe = null;
            let timer = null;
            let listenerId = null;
 
            const finish = (result) => {
                if (settled) return;
                settled = true;
 
                if (timer) clearTimeout(timer);
                if (listenerId !== null) GM_removeValueChangeListener(listenerId);
                if (iframe?.isConnected) iframe.remove();
                GM_deleteValue(key);
                resolve(result);
            };
 
            GM_deleteValue(key);
            listenerId = GM_addValueChangeListener(key, (_name, _oldValue, newValue) => {
                if (!newValue || newValue.jobId !== jobId) return;
                finish(newValue);
            });
 
            iframe = document.createElement('iframe');
            iframe.name = `${SCRIPT_PREFIX}${JSON.stringify({ jobId, sourceUrl: item.url })}`;
            iframe.src = item.url;
            iframe.setAttribute('aria-hidden', 'true');
            iframe.tabIndex = -1;
            iframe.style.cssText = [
                'position:fixed',
                'left:-10000px',
                'top:-10000px',
                'width:12px',
                'height:12px',
                'border:0',
                'opacity:0.01',
                'pointer-events:none',
            ].join(';');
 
            timer = setTimeout(() => {
                finish({
                    ok: false,
                    jobId,
                    error: 'Timed out waiting for FuckingFast. Open the link once in this browser, complete any visible check, then retry.',
                });
            }, WORKER_TIMEOUT_MS);
 
            (document.body || document.documentElement).appendChild(iframe);
            onWorkerReady?.({
                iframe,
                cancel: () => finish({ ok: false, jobId, cancelled: true, error: 'Cancelled.' }),
            });
        });
    }
 
    function getInsertionPoint(linkItems) {
        const firstAnchor = linkItems[0]?.anchor;
        if (!firstAnchor) return null;
 
        const directLinksSpoiler = firstAnchor.closest('.su-spoiler');
        if (directLinksSpoiler?.parentNode) {
            return { parent: directLinksSpoiler.parentNode, before: directLinksSpoiler };
        }
 
        const listItem = firstAnchor.closest('li');
        if (listItem) {
            let directChild = firstAnchor;
            while (directChild.parentElement && directChild.parentElement !== listItem) {
                directChild = directChild.parentElement;
            }
            return { parent: listItem, before: directChild };
        }
 
        return { parent: firstAnchor.parentNode, before: firstAnchor };
    }
 
    function createPanel(linkItems) {
        const mount = document.createElement('div');
        mount.id = PANEL_ID;
        mount.style.margin = '10px 0';
 
        const shadow = mount.attachShadow({ mode: 'open' });
        shadow.innerHTML = `
            <style>
                :host { all: initial; display: block; }
                * { box-sizing: border-box; }
                .panel {
                    font-family: Arial, Helvetica, sans-serif;
                    border: 1px solid #24890d;
                    border-left: 5px solid #24890d;
                    border-radius: 5px;
                    background: #f7faf5;
                    color: #172013;
                    padding: 12px;
                    line-height: 1.35;
                    box-shadow: 0 1px 4px rgba(0, 0, 0, .12);
                }
                .top, .actions, .status-line {
                    display: flex;
                    align-items: center;
                    gap: 8px;
                    flex-wrap: wrap;
                }
                .top { justify-content: space-between; margin-bottom: 9px; }
                .title { font-size: 16px; font-weight: 700; }
                .count { font-size: 12px; opacity: .75; }
                button {
                    appearance: none;
                    border: 1px solid #1d710b;
                    border-radius: 4px;
                    background: #24890d;
                    color: #fff;
                    padding: 7px 11px;
                    font-size: 13px;
                    font-weight: 700;
                    cursor: pointer;
                }
                button.secondary { background: #fff; color: #1d710b; }
                button:disabled { opacity: .55; cursor: default; }
                progress { width: 100%; height: 13px; margin: 9px 0 5px; accent-color: #24890d; }
                .status-line { justify-content: space-between; font-size: 12px; min-height: 17px; }
                .status { overflow-wrap: anywhere; }
                textarea {
                    display: none;
                    width: 100%;
                    min-height: 150px;
                    margin-top: 10px;
                    padding: 8px;
                    resize: vertical;
                    border: 1px solid #aeb9a9;
                    border-radius: 4px;
                    background: #fff;
                    color: #111;
                    font: 12px/1.45 Consolas, Monaco, monospace;
                    white-space: pre;
                }
                .log {
                    display: none;
                    max-height: 180px;
                    overflow: auto;
                    margin-top: 8px;
                    padding: 6px 8px;
                    border-radius: 4px;
                    background: rgba(0, 0, 0, .045);
                    font-size: 11px;
                }
                .log div { padding: 2px 0; overflow-wrap: anywhere; }
                .ok { color: #176b08; }
                .bad { color: #a01616; }
                .hint { margin-top: 7px; font-size: 11px; opacity: .72; }
            </style>
            <section class="panel">
                <div class="top">
                    <div>
                        <div class="title">FuckingFast direct-link extractor</div>
                        <div class="count">Found <span id="linkCount">${linkItems.length}</span> page links</div>
                    </div>
                    <div class="actions">
                        <button id="extractButton" type="button">Extract all links</button>
                        <button id="stopButton" class="secondary" type="button" disabled>Stop</button>
                    </div>
                </div>
                <progress id="progress" max="${linkItems.length}" value="0"></progress>
                <div class="status-line">
                    <span id="status" class="status">Ready.</span>
                    <span id="counter">0 / ${linkItems.length}</span>
                </div>
                <textarea id="output" readonly wrap="off" spellcheck="false" aria-label="Extracted direct links"></textarea>
                <div id="resultActions" class="actions" style="display:none; margin-top:8px;">
                    <button id="copyButton" type="button">Copy all links</button>
                    <button id="toggleLogButton" class="secondary" type="button">Show details</button>
                </div>
                <div id="log" class="log"></div>
            </section>
        `;
 
        return { mount, shadow };
    }
 
    function installPanel() {
        if (document.getElementById(PANEL_ID)) return true;
 
        const linkItems = findFuckingFastLinks();
        if (!linkItems.length) return false;
 
        const insertion = getInsertionPoint(linkItems);
        if (!insertion?.parent) return false;
 
        const { mount, shadow } = createPanel(linkItems);
        insertion.parent.insertBefore(mount, insertion.before);
 
        const extractButton = shadow.getElementById('extractButton');
        const stopButton = shadow.getElementById('stopButton');
        const copyButton = shadow.getElementById('copyButton');
        const toggleLogButton = shadow.getElementById('toggleLogButton');
        const progress = shadow.getElementById('progress');
        const status = shadow.getElementById('status');
        const counter = shadow.getElementById('counter');
        const output = shadow.getElementById('output');
        const resultActions = shadow.getElementById('resultActions');
        const log = shadow.getElementById('log');
        const linkCount = shadow.getElementById('linkCount');
 
        const state = {
            running: false,
            cancelled: false,
            activeFrame: null,
            activeCancel: null,
            successes: [],
            failures: [],
        };
 
        const addLog = (message, className = '') => {
            const row = document.createElement('div');
            row.className = className;
            row.textContent = message;
            log.appendChild(row);
            log.scrollTop = log.scrollHeight;
        };
 
        const updateOutput = () => {
            output.value = state.successes.map((entry) => entry.directUrl).join('\n');
            const hasResults = state.successes.length > 0 || state.failures.length > 0;
            output.style.display = state.successes.length ? 'block' : 'none';
            resultActions.style.display = hasResults ? 'flex' : 'none';
            copyButton.disabled = state.successes.length === 0;
        };
 
        const setRunning = (running) => {
            state.running = running;
            extractButton.disabled = running;
            stopButton.disabled = !running;
            extractButton.textContent = running ? 'Extracting…' : 'Extract all links';
        };
 
        const waitForRateLimit = async (delayMs, item, retryNumber, httpStatus) => {
            const deadline = Date.now() + delayMs;
            while (!state.cancelled && Date.now() < deadline) {
                const remainingMs = Math.max(0, deadline - Date.now());
                const seconds = Math.max(1, Math.ceil(remainingMs / 1_000));
                status.textContent = `Rate limited${httpStatus ? ` (HTTP ${httpStatus})` : ''}. Retrying ${item.filename} in ${seconds}s…`;
                await sleep(Math.min(500, remainingMs));
            }
            return !state.cancelled;
        };
 
        extractButton.addEventListener('click', async () => {
            if (state.running) return;
 
            const currentItems = findFuckingFastLinks();
            state.cancelled = false;
            state.successes = [];
            state.failures = [];
            log.replaceChildren();
            output.value = '';
            output.style.display = 'none';
            resultActions.style.display = 'none';
            linkCount.textContent = String(currentItems.length);
            progress.max = currentItems.length;
            progress.value = 0;
            counter.textContent = `0 / ${currentItems.length}`;
            setRunning(true);
 
            for (let index = 0; index < currentItems.length; index += 1) {
                if (state.cancelled) break;
 
                const item = currentItems[index];
                let result = null;
                let rateLimitRetries = 0;
 
                while (!state.cancelled) {
                    status.textContent = rateLimitRetries
                        ? `Retrying ${item.filename}`
                        : `Resolving ${item.filename}`;
 
                    result = await resolveInHiddenFrame(item, index + 1, ({ iframe, cancel }) => {
                        state.activeFrame = iframe;
                        state.activeCancel = cancel;
                    });
                    state.activeFrame = null;
                    state.activeCancel = null;
 
                    if (state.cancelled || !result?.rateLimited) break;
                    if (rateLimitRetries >= RATE_LIMIT_MAX_RETRIES) {
                        result.error = `${result.error || 'Rate limited.'} Retry limit reached.`;
                        break;
                    }
 
                    rateLimitRetries += 1;
                    const delayMs = calculateRateLimitDelay(rateLimitRetries, result.retryAfterMs || 0);
                    const delaySeconds = Math.max(1, Math.ceil(delayMs / 1_000));
                    addLog(
                        `⏳ ${item.filename}: rate limited${result.status ? ` (HTTP ${result.status})` : ''}; retry ${rateLimitRetries}/${RATE_LIMIT_MAX_RETRIES} in ${delaySeconds}s`,
                    );
 
                    if (!await waitForRateLimit(delayMs, item, rateLimitRetries, result.status)) break;
                }
 
                if (state.cancelled) break;
 
                if (result?.ok && isAcceptableDirectUrl(result.directUrl, item.url, result.evidence || 'weak')) {
                    state.successes.push({ ...item, ...result });
                    const strategy = result.strategy ? ` [${result.strategy}]` : '';
                    addLog(`✓ ${item.filename}${strategy}`, 'ok');
                } else {
                    const failure = { ...item, error: result.error || 'No usable direct URL was returned.' };
                    state.failures.push(failure);
                    addLog(`✗ ${item.filename}: ${failure.error}`, 'bad');
                }
 
                progress.value = index + 1;
                counter.textContent = `${index + 1} / ${currentItems.length}`;
                updateOutput();
 
            }
 
            setRunning(false);
            updateOutput();
 
            if (state.cancelled) {
                status.textContent = `Stopped. Resolved ${state.successes.length} link${state.successes.length === 1 ? '' : 's'}.`;
            } else if (state.failures.length) {
                status.textContent = `Finished: ${state.successes.length} resolved, ${state.failures.length} failed. See details for retry guidance.`;
            } else {
                status.textContent = `Finished: all ${state.successes.length} direct links resolved.`;
            }
        });
 
        stopButton.addEventListener('click', () => {
            state.cancelled = true;
            if (typeof state.activeCancel === 'function') state.activeCancel();
            if (state.activeFrame?.isConnected) state.activeFrame.remove();
            state.activeFrame = null;
            state.activeCancel = null;
            stopButton.disabled = true;
            status.textContent = 'Stopping…';
        });
 
        copyButton.addEventListener('click', () => {
            const text = state.successes.map((entry) => entry.directUrl).join('\n');
            if (!text) return;
 
            GM_setClipboard(text, 'text');
            const oldText = copyButton.textContent;
            copyButton.textContent = `Copied ${state.successes.length} link${state.successes.length === 1 ? '' : 's'}`;
            setTimeout(() => {
                copyButton.textContent = oldText;
            }, 1_200);
        });
 
        toggleLogButton.addEventListener('click', () => {
            const visible = log.style.display === 'block';
            log.style.display = visible ? 'none' : 'block';
            toggleLogButton.textContent = visible ? 'Show details' : 'Hide details';
        });
 
        return true;
    }
 
    function startFitGirlUi() {
        if (installPanel()) return;
 
        let attempts = 0;
        const observer = new MutationObserver(() => {
            attempts += 1;
            if (installPanel() || attempts > 150) observer.disconnect();
        });
        observer.observe(document.documentElement, { childList: true, subtree: true });
        setTimeout(() => observer.disconnect(), 45_000);
    }
 
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', startFitGirlUi, { once: true });
    } else {
        startFitGirlUi();
    }
})();