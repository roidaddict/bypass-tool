// ==UserScript==
// @name         Bypass Tool (local)
// @namespace    http://127.0.0.1:8471/
// @version      1.0.0
// @description  Adds an Unlock button on LootLabs / Work.ink / Linkvertise / social-unlock pages and resolves them through your local Bypass Tool server.
// @match        https://loot-link.com/*
// @match        https://*.loot-link.com/*
// @match        https://loot-links.com/*
// @match        https://*.loot-links.com/*
// @match        https://lootdest.org/*
// @match        https://*.lootdest.org/*
// @match        https://lootdest.com/*
// @match        https://*.lootdest.com/*
// @match        https://lootdest.info/*
// @match        https://lootdest.info/*
// @match        https://links.lootlabs.gg/*
// @match        https://lootlabs.gg/*
// @match        https://loot-reward.com/*
// @match        https://*.loot-reward.com/*
// @match        https://lootlinks.co/*
// @match        https://lootlinks.com/*
// @match        https://lootlink.org/*
// @match        https://linksloot.net/*
// @match        https://links-loot.com/*
// @match        https://lootlink.io/*
// @match        https://ultra-links.net/*
// @match        https://lootboost.net/*
// @match        https://fast-links.org/*
// @match        https://work.ink/*
// @match        https://*.work.ink/*
// @match        https://workink.net/*
// @match        https://*.workink.net/*
// @match        https://workink.me/*
// @match        https://*.workink.me/*
// @match        https://linkvertise.com/*
// @match        https://*.linkvertise.com/*
// @match        https://link-to.net/*
// @match        https://*.link-to.net/*
// @match        https://link-center.net/*
// @match        https://link-target.net/*
// @match        https://direct-link.net/*
// @match        https://file-link.net/*
// @match        https://up-to-down.net/*
// @match        https://link-hub.net/*
// @match        https://rekonise.com/*
// @match        https://sub2unlock.com/*
// @match        https://sub2unlock.net/*
// @match        https://sub4unlock.io/*
// @match        https://sub4unlock.com/*
// @match        https://ytsubme.com/*
// @match        https://mboost.me/*
// @match        https://lockr.so/*
// @match        https://lockr.net/*
// @match        https://cuttlinks.com/*
// @match        https://cuty.io/*
// @grant        GM_xmlhttpRequest
// @grant        GM_openInTab
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_registerMenuCommand
// @connect      127.0.0.1
// @connect      localhost
// @run-at       document-idle
// ==/UserScript==

(function () {
  'use strict';

  const SERVER = GM_getValue('bypass_server', 'http://127.0.0.1:8471');
  const AUTO_OPEN = GM_getValue('bypass_auto_open', false);
  const HOST = location.hostname;

  // don't pollute plain non-gate pages on multi-purpose hosts
  if (HOST === 'work.ink' && (location.pathname === '/' || location.pathname.startsWith('/_api/'))) return;
  if (HOST === 'lootlabs.gg' && location.pathname === '/') return;
  if (HOST === 'linkvertise.com' && location.pathname === '/') return;
  if (window.top !== window.self) return;

  GM_registerMenuCommand('Toggle auto-open destination', () => {
    GM_setValue('bypass_auto_open', !GM_getValue('bypass_auto_open', false));
    alert('Bypass Tool: auto-open is now ' + (GM_getValue('bypass_auto_open', false) ? 'ON' : 'OFF'));
  });
  GM_registerMenuCommand('Set server URL', () => {
    const v = prompt('Bypass Tool server URL', SERVER);
    if (v) GM_setValue('bypass_server', v.replace(/\/+$/, ''));
  });

  // ---- isolated UI (shadow DOM) ----
  const host = document.createElement('div');
  host.id = 'local-bypass-tool-root';
  host.style.cssText = 'position:fixed;inset:auto 0 0 auto;z-index:2147483647;';
  document.documentElement.appendChild(host);
  const root = host.attachShadow({ mode: 'open' });
  root.innerHTML = `
    <style>
      :host { all: initial; }
      * { box-sizing: border-box; font-family: ui-sans-serif, system-ui, "Segoe UI", Roboto, sans-serif; }
      .fab {
        position: fixed; right: 18px; bottom: 18px; display: inline-flex; align-items: center; gap: 8px;
        background: linear-gradient(135deg, #5ac8b4, #3ba38f); color: #06120f; border: none;
        border-radius: 999px; padding: 12px 18px; font-size: 14px; font-weight: 700; cursor: pointer;
        box-shadow: 0 10px 30px rgba(0,0,0,.45), 0 0 0 1px rgba(255,255,255,.08) inset;
        transition: transform .1s ease, filter .15s ease;
      }
      .fab:hover { filter: brightness(1.08); }
      .fab:active { transform: translateY(1px); }
      .fab[disabled] { opacity: .7; cursor: default; }
      .fab.busy { background: linear-gradient(135deg, #2c6e63, #24564e); color: #d7fff7; }
      .panel {
        position: fixed; right: 18px; bottom: 76px; width: min(420px, calc(100vw - 36px));
        background: #111317; color: #e8eaed; border: 1px solid #2a3039; border-radius: 14px;
        padding: 14px; box-shadow: 0 24px 70px rgba(0,0,0,.55); display: none;
      }
      .panel.on { display: block; }
      .head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
      .title { font-size: 12px; letter-spacing: .08em; text-transform: uppercase; color: #8b93a1; }
      .x { background: none; border: none; color: #8b93a1; font-size: 18px; cursor: pointer; line-height: 1; padding: 2px 6px; }
      .x:hover { color: #fff; }
      .msg { font-size: 12.5px; color: #8b93a1; line-height: 1.5; word-break: break-word; }
      .msg.err { color: #ff9d95; }
      a.dest {
        display: block; margin-top: 8px; color: #9ff5e5; text-decoration: none; font-size: 12px;
        font-family: ui-monospace, Consolas, monospace; word-break: break-all; line-height: 1.5;
        background: rgba(0,0,0,.3); border: 1px solid rgba(90,200,180,.25); border-radius: 9px; padding: 9px 10px;
      }
      a.dest:hover { text-decoration: underline; }
      .btns { display: flex; gap: 8px; margin-top: 10px; }
      .btns button, .btns a {
        flex: 1; text-align: center; text-decoration: none; cursor: pointer; border-radius: 9px;
        padding: 9px 10px; font-size: 12.5px; font-weight: 700; border: 1px solid #2a3039;
        background: #181c22; color: #e8eaed;
      }
      .btns .primary { background: linear-gradient(135deg, #5ac8b4, #3ba38f); color: #06120f; border-color: transparent; }
    </style>
    <button class="fab" id="fab" title="Unlock this link with your local Bypass Tool">&#9889; Unlock</button>
    <div class="panel" id="panel">
      <div class="head"><span class="title">Bypass Tool</span><button class="x" id="x">&times;</button></div>
      <div class="msg" id="msg">Resolving gate...</div>
      <div class="btns" id="btns" style="display:none">
        <a class="primary" id="open" target="_blank" rel="noopener">Open destination</a>
        <button id="copy">Copy</button>
      </div>
    </div>
  `;
  const fab = root.getElementById('fab');
  const panel = root.getElementById('panel');
  const msg = root.getElementById('msg');
  const btns = root.getElementById('btns');
  const openA = root.getElementById('open');
  const copyB = root.getElementById('copy');
  let lastDest = '';
  let working = false;

  root.getElementById('x').onclick = () => panel.classList.remove('on');
  copyB.onclick = async () => {
    try { await navigator.clipboard.writeText(lastDest); msg.textContent = 'Copied to clipboard.'; }
    catch (e) { msg.textContent = 'Copy failed.'; }
  };

  function askServer() {
    if (working) return;
    working = true;
    panel.classList.add('on');
    btns.style.display = 'none';
    msg.className = 'msg';
    msg.textContent = 'Resolving gate... (LootLabs can take 15-40s while the captcha widget runs)';
    fab.disabled = true;
    fab.classList.add('busy');
    fab.innerHTML = 'Resolving...';

    GM_xmlhttpRequest({
      method: 'POST',
      url: SERVER + '/api/bypass',
      headers: { 'Content-Type': 'application/json' },
      data: JSON.stringify({ url: location.href }),
      timeout: 180000,
      onload: (res) => {
        let j = {};
        try { j = JSON.parse(res.responseText); } catch (e) {}
        if (j.ok && j.destination) {
          lastDest = j.destination;
          msg.className = 'msg';
          msg.textContent = 'Unlocked via ' + (j.service || 'engine') + ' in ' + (j.ms || 0) + ' ms';
          openA.href = j.destination;
          btns.style.display = 'flex';
          if (GM_getValue('bypass_auto_open', false)) GM_openInTab(j.destination, { active: true, insert: true });
        } else {
          msg.className = 'msg err';
          msg.textContent = 'Failed: ' + (j.error || ('server returned HTTP ' + res.status));
          if (j.log && j.log.length) msg.textContent += ' | ' + j.log.slice(-2).join(' | ');
        }
        done();
      },
      onerror: () => {
        msg.className = 'msg err';
        msg.textContent = 'Local server not reachable at ' + SERVER + '. Start it with: python server.py';
        done();
      },
      ontimeout: () => {
        msg.className = 'msg err';
        msg.textContent = 'Timed out waiting for the local server.';
        done();
      },
    });
  }

  function done() {
    working = false;
    fab.disabled = false;
    fab.classList.remove('busy');
    fab.innerHTML = '&#9889; Unlock';
  }

  fab.onclick = askServer;
})();
