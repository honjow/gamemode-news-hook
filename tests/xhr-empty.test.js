const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { createContext, runInContext } = require('node:vm');
const assert = require('node:assert/strict');
const { test } = require('node:test');

const hook = readFileSync(join(__dirname, '../src/lib/js/xhr-hook.js'), 'utf8');
const rawValve = JSON.stringify({ events: [{ gid: '42', event_name: 'Steam original' }] });
const target = 'https://store.steampowered.com/events/ajaxgetadjacentpartnerevents/?appid=1675200';
const entry = { channel: 'rel', title: 'Community', body: 'Update', timestamp: 1 };

function setup() {
    let touched = 0;
    const requests = [];
    class MockXHR {
        open(_method, url) { this.url = url; }
        send() {
            requests.push(this);
            this.readyState = 4;
            this.status = 200;
            this.nativeBody = rawValve;
        }
        get responseText() { return this.nativeBody; }
        get response() { return this.nativeBody; }
    }
    const window = {};
    const context = createContext({
        window,
        document: { body: null },
        XMLHttpRequest: MockXHR,
        g_PartnerEventStore: { m_mapAppIDToGIDs: { delete() { touched++; } } },
    });
    function inject(raw, branch = 'rel', mirrors = []) {
        const js = hook.replace("/*CURRENT_BRANCH*/''", JSON.stringify(branch))
            .replace('/*PREFETCHED_EVENTS*/null', JSON.stringify(raw))
            .replace('/*REPO_MIRRORS*/[]', JSON.stringify(mirrors));
        return JSON.parse(runInContext(js, context));
    }
    function valveResponse() {
        const req = new MockXHR();
        req.open('GET', target);
        req.send();
        return req.responseText;
    }
    return { context, window, requests, inject, valveResponse, touched: () => touched };
}

test('an initial nonmatching or empty feed is live without replacing Steam cards', () => {
    for (const raw of [[], [entry], null]) {
        const f = setup();
        assert.equal(f.inject(raw, 'rc').events, 0);
        assert.equal(typeof f.window.__skGen, 'number');
        assert.equal(typeof f.window.__skApply, 'function');
        assert.equal(f.requests.length, 0);
        assert.equal(f.touched(), 0);
        assert.equal(f.valveResponse(), rawValve);
    }
});

test('both contexts can recover from empty, and a valid empty refresh clears replacement', () => {
    for (const f of [setup(), setup()]) {
        f.inject([]);
        const gen = f.window.__skGen;
        assert.equal(f.window.__skApply(f.window.__skParseRepo([entry])), 1);
        assert.equal(f.window.__skGen, gen);
        assert.equal(JSON.parse(f.valveResponse()).events[0].event_name, 'Community');
        assert.equal(f.window.__skParseRepo({ invalid: true }), null);
        assert.equal(f.window.__skApply(f.window.__skParseRepo([])), 0);
        assert.equal(f.window.__skOurTitle, '');
        assert.equal(f.valveResponse(), rawValve);
    }
});

test('changing branch replaces the old generation and serves native cards when unmatched', () => {
    const f = setup();
    f.inject([entry]);
    assert.equal(JSON.parse(f.valveResponse()).events[0].event_name, 'Community');
    const oldApply = f.window.__skApply;
    const oldGen = f.window.__skGen;
    f.inject([entry], 'rc');
    assert.notEqual(f.window.__skGen, oldGen);
    assert.equal(oldApply([{ event_name: 'stale' }]), 0);
    assert.equal(f.valveResponse(), rawValve);
    f.window.__skApply(f.window.__skParseRepo([{ ...entry, channel: 'rc' }]));
    assert.equal(JSON.parse(f.valveResponse()).events[0].event_name, 'Community');
});

test('a malformed first mirror falls back; a valid empty feed does not', () => {
    const f = setup();
    f.inject([entry], 'rel', ['https://a.invalid', 'https://b.invalid']);
    f.window.__skLastRefresh = 0;
    f.valveResponse();
    const first = f.requests.find(req => req.url === 'https://a.invalid');
    first.nativeBody = '{}';
    first.onload();
    const second = f.requests.find(req => req.url === 'https://b.invalid');
    assert.ok(second);
    second.nativeBody = '[]';
    second.onload();
    assert.equal(f.window.__skOurTitle, '');
    assert.equal(f.valveResponse(), rawValve);
});
