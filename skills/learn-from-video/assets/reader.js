'use strict';
// Local-only progressive enhancement with zero-FOUC theme bootstrap.
(() => {
  const root = document.documentElement;
  root.classList.remove('no-js');
  const THEME_KEY = 'lesson-reader-theme';
  const SLASH_KEY = 'lesson-reader-slash-shortcut';

  const applyTheme = theme => {
    const resolved = theme === 'dark' ? 'dark' : 'light';
    root.setAttribute('data-theme', resolved);
    root.style.colorScheme = resolved;
    return resolved;
  };

  let savedTheme = null;
  try {
    savedTheme = window.localStorage.getItem(THEME_KEY);
  } catch (_) {}
  if (savedTheme !== 'dark' && savedTheme !== 'light') {
    savedTheme = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  applyTheme(savedTheme);

  const init = () => {
    const reducedMotion = () => window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const scrollToEl = el => {
      if (!el) return;
      el.scrollIntoView({ behavior: reducedMotion() ? 'auto' : 'smooth', block: 'start' });
    };

    // 1. Universal pointer vs. keyboard focus modality tracking.
    const modalityAC = new AbortController();
    const { signal } = modalityAC;
    const setModality = mode => { root.dataset.inputModality = mode; };
    document.addEventListener('pointerdown', () => setModality('pointer'), { capture: true, passive: true, signal });
    document.addEventListener('mousedown', () => setModality('pointer'), { capture: true, passive: true, signal });
    document.addEventListener('keydown', event => {
      if (event.key === 'Shift' || event.key === 'Control' || event.key === 'Alt' || event.key === 'Meta') return;
      if (
        event.key === 'Tab' ||
        event.key === 'Enter' ||
        event.key === ' ' ||
        event.key === 'Escape' ||
        event.key === '/' ||
        event.key.startsWith('Arrow')
      ) {
        setModality('keyboard');
      }
    }, { capture: true, signal });
    window.addEventListener('blur', () => {
      if (root.dataset.inputModality === 'pointer') {
        delete root.dataset.inputModality;
      }
    }, { signal });
    window.addEventListener('pagehide', () => modalityAC.abort(), { once: true });

    // 1b. Print support: expand closed self-checks during print and restore afterward.
    window.addEventListener('beforeprint', () => {
      for (const el of document.querySelectorAll('details:not(.contents)')) {
        if (!el.open) {
          el.dataset.printOpened = 'true';
          el.open = true;
        }
      }
    });
    window.addEventListener('afterprint', () => {
      for (const el of document.querySelectorAll('details[data-print-opened="true"]')) {
        el.open = false;
        delete el.dataset.printOpened;
      }
    });

    // 2. Light / Dark theme toggle.
    const themeBtn = document.querySelector('#reader-theme-btn');
    const syncThemeButton = theme => {
      if (!themeBtn) return;
      const isDark = theme === 'dark';
      themeBtn.setAttribute('aria-pressed', String(isDark));
      themeBtn.setAttribute('aria-label', isDark ? 'Switch to light theme' : 'Switch to dark theme');
      const label = themeBtn.querySelector('.theme-label');
      if (label) label.textContent = isDark ? 'Light' : 'Dark';
    };
    syncThemeButton(root.getAttribute('data-theme') || 'light');
    if (themeBtn) {
      themeBtn.addEventListener('click', () => {
        const next = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
        applyTheme(next);
        syncThemeButton(next);
        try { window.localStorage.setItem(THEME_KEY, next); } catch (_) {}
      });
    }

    // 3. Figure zoom modal dialog.
    const figureDialog = document.querySelector('#figure-dialog');
    const figureTitle = document.querySelector('#figure-title');
    const figureView = document.querySelector('.image-view');
    const sizeButton = document.querySelector('#figure-size');
    const closeFigureBtn = document.querySelector('#figure-close');
    let figureOpener = null;

    if (figureDialog && figureView && sizeButton && closeFigureBtn) {
      for (const button of document.querySelectorAll('button.zoom')) {
        button.addEventListener('click', () => {
          figureOpener = button;
          const source = button.querySelector('img');
          const image = document.createElement('img');
          image.src = source.src;
          image.alt = source.alt;
          image.style.setProperty('--native-width', `${Number(source.getAttribute('width')) || source.naturalWidth}px`);
          figureView.replaceChildren(image);
          figureView.classList.remove('actual');
          figureView.scrollTo(0, 0);
          sizeButton.setAttribute('aria-pressed', 'false');
          sizeButton.textContent = 'Actual size';
          figureTitle.textContent = source.alt.split('. Source:')[0];
          figureDialog.showModal();
        });
      }
      sizeButton.addEventListener('click', () => {
        const actual = figureView.classList.toggle('actual');
        sizeButton.setAttribute('aria-pressed', String(actual));
        sizeButton.textContent = actual ? 'Fit image' : 'Actual size';
      });
      closeFigureBtn.addEventListener('click', () => figureDialog.close());
      figureDialog.addEventListener('click', event => {
        const r = figureDialog.getBoundingClientRect();
        if (
          event.target === figureDialog &&
          (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom)
        ) {
          figureDialog.close();
        }
      });
      figureDialog.addEventListener('close', () => {
        figureView.replaceChildren();
        figureOpener?.focus({ preventScroll: true });
      });
    }

    // 4. Contents disclosure navigation.
    for (const anchor of document.querySelectorAll('.contents a')) {
      anchor.addEventListener('click', () => {
        const details = anchor.closest('details');
        if (details) details.open = false;
        requestAnimationFrame(() => {
          const target = document.getElementById(anchor.getAttribute('href').slice(1));
          target?.scrollIntoView();
          target?.focus({ preventScroll: true });
        });
      });
    }

    // 5. Inline citation floating popover (falls back to native #source-N without JS).
    const popover = document.querySelector('#reader-cite-popover');
    const popEyebrow = document.querySelector('#reader-cite-eyebrow');
    const popTitle = document.querySelector('#reader-cite-title');
    const popUrl = document.querySelector('#reader-cite-url');
    const popJump = document.querySelector('#reader-cite-jump');
    const popClose = document.querySelector('#reader-cite-close');
    let activeCiteTrigger = null;

    const flashElement = el => {
      if (!el) return;
      el.classList.remove('jump-highlight');
      void el.offsetWidth;
      el.classList.add('jump-highlight');
    };

    const popoverFocusable = () => {
      if (!popover) return [];
      return Array.from(popover.querySelectorAll('button:not([hidden]), a[href]:not([hidden])'))
        .filter(el => !el.hidden && el.offsetParent !== null);
    };

    const positionPopover = trigger => {
      if (!popover || !trigger) return;
      const tr = trigger.getBoundingClientRect();
      const vw = document.documentElement.clientWidth;
      const vh = window.innerHeight;
      popover.style.left = '12px';
      popover.style.top = '12px';
      const pr = popover.getBoundingClientRect();
      const left = Math.max(12, Math.min(tr.left - pr.width / 2 + tr.width / 2, vw - pr.width - 12));
      let top = tr.bottom + 8;
      if (top + pr.height > vh - 12 && tr.top - pr.height - 8 >= 12) {
        top = tr.top - pr.height - 8;
      } else {
        top = Math.max(12, Math.min(top, vh - pr.height - 12));
      }
      popover.style.left = `${Math.round(left)}px`;
      popover.style.top = `${Math.round(top)}px`;
    };

    const closePopover = (restoreFocus = true) => {
      if (!popover || popover.hidden) return;
      popover.hidden = true;
      const opener = activeCiteTrigger;
      activeCiteTrigger = null;
      if (opener) {
        opener.setAttribute('aria-expanded', 'false');
        if (restoreFocus) opener.focus({ preventScroll: true });
      }
    };

    if (popover && popEyebrow && popTitle && popUrl && popJump && popClose) {
      for (const link of document.querySelectorAll('a.citation[data-cite]')) {
        link.addEventListener('click', event => {
          event.preventDefault();
          if (activeCiteTrigger === link && !popover.hidden) {
            closePopover(true);
            return;
          }
          if (activeCiteTrigger) activeCiteTrigger.setAttribute('aria-expanded', 'false');
          const targetId = link.getAttribute('href').slice(1);
          const sourceEl = document.getElementById(targetId);
          if (!sourceEl) return;
          const num = link.dataset.cite || '';
          const titleText = sourceEl.dataset.sourceTitle || sourceEl.textContent.trim();
          const url = sourceEl.dataset.sourceUrl || '';

          activeCiteTrigger = link;
          link.setAttribute('aria-expanded', 'true');
          popEyebrow.textContent = `Source [${num}]`;
          popTitle.textContent = titleText;
          if (url) {
            popUrl.setAttribute('href', url);
            popUrl.hidden = false;
          } else {
            popUrl.removeAttribute('href');
            popUrl.hidden = true;
          }
          popJump.setAttribute('href', '#' + targetId);
          popover.hidden = false;
          positionPopover(link);
          popClose.focus({ preventScroll: true });
        });
      }

      popClose.addEventListener('click', () => closePopover(true));
      popJump.addEventListener('click', event => {
        const targetId = popJump.getAttribute('href').slice(1);
        const target = document.getElementById(targetId);
        if (!target) return;
        event.preventDefault();
        closePopover(false);
        if (!target.hasAttribute('tabindex')) target.setAttribute('tabindex', '-1');
        scrollToEl(target);
        target.focus({ preventScroll: true });
        flashElement(target);
      });

      // Keep logical focus order (WCAG 2.4.3): Tab past popover bounds closes and restores trigger focus.
      popover.addEventListener('keydown', event => {
        if (event.key !== 'Tab' || popover.hidden) return;
        const focusables = popoverFocusable();
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          closePopover(true);
        } else if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          closePopover(true);
        }
      });

      popover.addEventListener('focusout', event => {
        if (popover.hidden) return;
        const next = event.relatedTarget;
        // Interior non-focusable clicks (e.g., selecting citation title text) yield relatedTarget === null;
        // outside clicks are handled cleanly by the document click listener below.
        if (!next) return;
        if (popover.contains(next) || activeCiteTrigger?.contains(next)) return;
        closePopover(false);
      });

      document.addEventListener('click', event => {
        if (popover.hidden) return;
        if (popover.contains(event.target) || activeCiteTrigger?.contains(event.target)) return;
        closePopover(false);
      });

      document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !popover.hidden) {
          event.preventDefault();
          closePopover(true);
        }
      });

      window.addEventListener('resize', () => {
        if (!popover.hidden && activeCiteTrigger) positionPopover(activeCiteTrigger);
      }, { passive: true });

      window.addEventListener('scroll', () => {
        if (popover.hidden || !activeCiteTrigger) return;
        const tr = activeCiteTrigger.getBoundingClientRect();
        if (tr.bottom < 0 || tr.top > window.innerHeight) {
          closePopover(false);
        } else {
          positionPopover(activeCiteTrigger);
        }
      }, { passive: true });
    }

    // 6. Instant Offline Search & Concept Jump (Ctrl/Cmd+K + optional WCAG 2.1.4 toggleable / key).
    const searchDialog = document.querySelector('#search-dialog');
    const searchBtn = document.querySelector('#reader-search-btn');
    const searchClose = document.querySelector('#reader-search-close');
    const searchInput = document.querySelector('#reader-search-input');
    const searchResults = document.querySelector('#reader-search-results');
    const searchStatus = document.querySelector('#reader-search-status');
    const shortcutToggle = document.querySelector('#reader-shortcut-toggle');
    let searchOpener = null;
    let searchIndex = null;
    let searchJumped = false;

    let slashEnabled = true;
    try {
      const savedSlash = window.localStorage.getItem(SLASH_KEY);
      if (savedSlash === 'off') slashEnabled = false;
    } catch (_) {}
    if (shortcutToggle) {
      shortcutToggle.checked = slashEnabled;
      shortcutToggle.addEventListener('change', () => {
        slashEnabled = shortcutToggle.checked;
        try { window.localStorage.setItem(SLASH_KEY, slashEnabled ? 'on' : 'off'); } catch (_) {}
      });
    }

    const visibleSearchText = el => {
      const clone = el.cloneNode(true);
      const disclosures = [];
      if (clone.tagName === 'DETAILS') disclosures.push(clone);
      disclosures.push(...clone.querySelectorAll('details'));
      for (const details of disclosures) {
        for (const child of Array.from(details.childNodes)) {
          if (!(child.nodeType === 1 && child.tagName === 'SUMMARY')) {
            child.remove();
          }
        }
      }
      return clone.textContent.replace(/\s+/g, ' ').trim();
    };

    const buildSearchIndex = () => {
      const main = document.querySelector('#reading');
      if (!main) return [];
      const entries = [];
      let currentSection = document.querySelector('h1')?.textContent.trim() || 'Lesson';

      const walk = rootNode => {
        for (const el of rootNode.children) {
          if (el.classList.contains('reading-tools')) continue;
          const tag = (el.tagName || '').toUpperCase();
          if (/^H[23456]$/.test(tag)) {
            const text = visibleSearchText(el);
            if (text) {
              if (/^H[234]$/.test(tag)) currentSection = text;
              entries.push({ el, kind: 'Section', section: '', text, lower: text.toLowerCase(), boost: 3 });
            }
          } else if (el.classList.contains('epistemic-note')) {
            const label = el.querySelector('.epistemic-label')?.textContent.trim() || 'Note';
            const clone = el.cloneNode(true);
            clone.querySelectorAll('.epistemic-label').forEach(n => n.remove());
            const body = visibleSearchText(clone);
            if (body) {
              entries.push({ el, kind: label, section: currentSection, text: body, lower: body.toLowerCase(), boost: 2 });
            }
          } else if (tag === 'FIGURE') {
            const capEl = Array.from(el.querySelectorAll('figcaption')).find(c => !c.closest('details:not(.contents)'));
            const cap = capEl ? visibleSearchText(capEl) : '';
            const visibleAlts = Array.from(el.querySelectorAll('img'))
              .filter(img => !img.closest('details:not(.contents)'))
              .map(img => (img.getAttribute('alt') || '').trim())
              .filter(Boolean);
            const combined = [cap, ...visibleAlts].filter(Boolean).join(' — ');
            if (combined) {
              entries.push({ el, kind: 'Figure', section: currentSection, text: combined, lower: combined.toLowerCase(), boost: 2 });
            }
            for (const det of el.querySelectorAll('details:not(.contents)')) {
              if (det.parentElement?.closest('details:not(.contents)')) continue;
              const summary = det.querySelector(':scope > summary');
              const stext = summary ? summary.textContent.replace(/\s+/g, ' ').trim() : '';
              if (stext) {
                entries.push({ el: summary, kind: 'Check', section: currentSection, text: stext, lower: stext.toLowerCase(), boost: 1.2 });
              }
            }
          } else if (el.classList.contains('table-scroll')) {
            const text = visibleSearchText(el);
            if (text) {
              entries.push({ el, kind: 'Table', section: currentSection, text, lower: text.toLowerCase(), boost: 1.5 });
            }
          } else if (tag === 'P' || tag === 'BLOCKQUOTE' || tag === 'PRE') {
            const text = visibleSearchText(el);
            if (text) {
              entries.push({ el, kind: 'Passage', section: currentSection, text, lower: text.toLowerCase(), boost: 1 });
            }
          } else if (tag === 'MATH') {
            const text = visibleSearchText(el);
            if (text) {
              entries.push({ el, kind: 'Formula', section: currentSection, text, lower: text.toLowerCase(), boost: 1.4 });
            }
          } else if (tag === 'UL' || tag === 'OL') {
            for (const li of el.children) {
              const text = visibleSearchText(li);
              if (text) {
                const kind = li.hasAttribute('data-source-num') ? 'Reference' : 'List item';
                entries.push({ el: li, kind, section: currentSection, text, lower: text.toLowerCase(), boost: 1 });
              }
            }
          } else if (tag === 'DL') {
            let termText = '';
            for (const child of el.children) {
              if (child.tagName === 'DT') {
                termText = visibleSearchText(child);
                if (termText) {
                  entries.push({ el: child, kind: 'Term', section: currentSection, text: termText, lower: termText.toLowerCase(), boost: 1.8 });
                }
              } else if (child.tagName === 'DD') {
                const defText = visibleSearchText(child);
                const combined = termText ? `${termText}: ${defText}` : defText;
                if (combined) {
                  entries.push({ el: child, kind: 'Definition', section: currentSection, text: combined, lower: combined.toLowerCase(), boost: 1.2 });
                }
              }
            }
          } else if (tag === 'DETAILS') {
            // Index only the <summary> prompt so hidden self-check answers are never spoiled in search snippets.
            const summary = el.querySelector(':scope > summary');
            const text = summary ? summary.textContent.replace(/\s+/g, ' ').trim() : '';
            if (text) {
              entries.push({ el: summary, kind: 'Check', section: currentSection, text, lower: text.toLowerCase(), boost: 1.2 });
            }
          } else if (
            (tag === 'DIV' || tag === 'SECTION' || tag === 'ARTICLE' || tag === 'ASIDE')
            && !el.querySelector('h1,h2,h3,h4,h5,h6,p,blockquote,pre,ul,ol,dl,figure,table,details,div,section,article,aside,math')
          ) {
            const text = visibleSearchText(el);
            if (text) {
              entries.push({ el, kind: 'Passage', section: currentSection, text, lower: text.toLowerCase(), boost: 1 });
            }
          } else if (el.children.length) {
            if (tag === 'DIV' || tag === 'SECTION' || tag === 'ARTICLE' || tag === 'ASIDE') {
              // Index direct text nodes AND direct inline elements (e.g. <strong>, <em>, <code>, <a>)
              // inside mixed-content wrappers while delegating block children to walk(el) and staying spoiler-safe.
              const blockTags = new Set([
                'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'P', 'BLOCKQUOTE', 'PRE',
                'UL', 'OL', 'DL', 'FIGURE', 'TABLE', 'DETAILS', 'DIV', 'SECTION',
                'ARTICLE', 'ASIDE', 'MATH', 'HR',
              ]);
              const inlineParts = [];
              for (const child of el.childNodes) {
                if (child.nodeType === 3) {
                  const t = child.textContent.replace(/\s+/g, ' ').trim();
                  if (t) inlineParts.push(t);
                } else if (child.nodeType === 1) {
                  const ctag = (child.tagName || '').toUpperCase();
                  if (!blockTags.has(ctag) && !child.classList.contains('table-scroll') && !child.classList.contains('reading-tools')) {
                    const t = visibleSearchText(child);
                    if (t) inlineParts.push(t);
                  }
                }
              }
              const inlineText = inlineParts.join(' ').replace(/\s+/g, ' ').trim();
              if (inlineText) {
                entries.push({ el, kind: 'Passage', section: currentSection, text: inlineText, lower: inlineText.toLowerCase(), boost: 1 });
              }
            }
            walk(el);
          }
        }
      };
      walk(main);
      return entries;
    };

    const createHighlightedSnippet = (text, tokens) => {
      const frag = document.createDocumentFragment();
      const lower = text.toLowerCase();
      let firstPos = -1;
      let firstLen = 0;
      for (const tok of tokens) {
        const idx = lower.indexOf(tok);
        if (idx !== -1 && (firstPos === -1 || idx < firstPos)) {
          firstPos = idx;
          firstLen = tok.length;
        }
      }
      if (firstPos === -1) firstPos = 0;
      const start = Math.max(0, firstPos - 44);
      const end = Math.min(text.length, Math.max(start + 150, firstPos + firstLen + 24));
      let slice = text.slice(start, end);
      const relMatchStart = firstPos - start;
      const relMatchEnd = relMatchStart + firstLen;

      if (start > 0) {
        const firstSpace = slice.indexOf(' ');
        if (firstSpace !== -1 && firstSpace < relMatchStart) {
          slice = '…' + slice.slice(firstSpace + 1);
        } else {
          slice = '…' + slice;
        }
      }
      if (end < text.length) {
        const lastSpace = slice.lastIndexOf(' ');
        const shiftedMatchEnd = relMatchEnd + 1;
        if (lastSpace !== -1 && lastSpace > shiftedMatchEnd) {
          slice = slice.slice(0, lastSpace) + '…';
        } else {
          slice = slice + '…';
        }
      }

      const escaped = tokens
        .slice()
        .sort((a, b) => b.length - a.length)
        .map(t => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
      const re = new RegExp(`(${escaped.join('|')})`, 'gi');
      let last = 0;
      let match;
      while ((match = re.exec(slice)) !== null) {
        if (match.index > last) frag.appendChild(document.createTextNode(slice.slice(last, match.index)));
        const mark = document.createElement('mark');
        mark.textContent = match[0];
        frag.appendChild(mark);
        last = match.index + match[0].length;
        if (!match[0].length) break;
      }
      if (last < slice.length) frag.appendChild(document.createTextNode(slice.slice(last)));
      return frag;
    };

    const jumpToEntry = entry => {
      searchJumped = true;
      searchDialog.close();
      if (!entry.el.hasAttribute('tabindex') && entry.el.tagName !== 'SUMMARY') {
        entry.el.setAttribute('tabindex', '-1');
      }
      scrollToEl(entry.el);
      entry.el.focus({ preventScroll: true });
      flashElement(entry.el);
    };

    const renderSearchResults = query => {
      if (!searchIndex) searchIndex = buildSearchIndex();
      const trimmed = query.trim();
      searchResults.replaceChildren();

      if (!trimmed) {
        const sections = searchIndex.filter(e => e.kind === 'Section');
        searchStatus.textContent = sections.length
          ? `${sections.length} sections — type to search all passages, notes, tables, and figures`
          : 'Type to search this lesson';
        for (const item of sections.slice(0, 12)) {
          const li = document.createElement('li');
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'search-result-btn';
          const meta = document.createElement('span');
          meta.className = 'search-result-meta';
          meta.textContent = 'Section';
          const snippet = document.createElement('span');
          snippet.className = 'search-result-snippet';
          snippet.textContent = item.text;
          btn.append(meta, snippet);
          btn.addEventListener('click', () => jumpToEntry(item));
          li.appendChild(btn);
          searchResults.appendChild(li);
        }
        return;
      }

      const lowerQuery = trimmed.toLowerCase();
      const tokens = lowerQuery.split(/\s+/).filter(Boolean);
      const hits = [];
      for (const item of searchIndex) {
        if (!tokens.every(tok => item.lower.includes(tok))) continue;
        let score = item.boost;
        if (item.lower.includes(lowerQuery)) score += 2;
        if (item.lower.startsWith(lowerQuery)) score += 2;
        hits.push({ item, score });
      }
      hits.sort((a, b) => b.score - a.score);

      searchStatus.textContent = hits.length === 1 ? '1 match' : `${hits.length} matches`;
      if (!hits.length) {
        const li = document.createElement('li');
        li.className = 'search-empty';
        li.textContent = `No matches for “${trimmed}”.`;
        searchResults.appendChild(li);
        return;
      }

      for (const { item } of hits.slice(0, 24)) {
        const li = document.createElement('li');
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'search-result-btn';
        const meta = document.createElement('span');
        meta.className = 'search-result-meta';
        meta.textContent = item.kind;
        if (item.section) {
          const sec = document.createElement('span');
          sec.className = 'search-result-section';
          sec.textContent = `· ${item.section}`;
          meta.appendChild(sec);
        }
        const snippet = document.createElement('span');
        snippet.className = 'search-result-snippet';
        snippet.appendChild(createHighlightedSnippet(item.text, tokens));
        btn.append(meta, snippet);
        btn.addEventListener('click', () => jumpToEntry(item));
        li.appendChild(btn);
        searchResults.appendChild(li);
      }
    };

    const openSearch = openerEl => {
      if (!searchDialog || searchDialog.open) return;
      closePopover(false);
      searchOpener = openerEl || document.activeElement;
      searchJumped = false;
      searchDialog.showModal();
      renderSearchResults(searchInput.value);
      searchInput.focus();
      searchInput.select();
    };

    if (searchDialog && searchBtn && searchClose && searchInput && searchResults && searchStatus) {
      searchBtn.addEventListener('click', () => openSearch(searchBtn));
      searchClose.addEventListener('click', () => searchDialog.close());
      searchInput.addEventListener('input', () => renderSearchResults(searchInput.value));
      searchInput.addEventListener('keydown', event => {
        if (event.key === 'Escape') {
          event.preventDefault();
          searchDialog.close();
        } else if (event.key === 'ArrowDown') {
          const first = searchResults.querySelector('.search-result-btn');
          if (first) {
            event.preventDefault();
            first.focus();
          }
        } else if (event.key === 'Enter') {
          const first = searchResults.querySelector('.search-result-btn');
          if (first) {
            event.preventDefault();
            first.click();
          }
        }
      });
      searchResults.addEventListener('keydown', event => {
        const buttons = Array.from(searchResults.querySelectorAll('.search-result-btn'));
        const idx = buttons.indexOf(document.activeElement);
        if (idx === -1) return;
        if (event.key === 'ArrowDown' && idx < buttons.length - 1) {
          event.preventDefault();
          buttons[idx + 1].focus();
        } else if (event.key === 'ArrowUp') {
          event.preventDefault();
          if (idx === 0) searchInput.focus();
          else buttons[idx - 1].focus();
        }
      });
      searchDialog.addEventListener('click', event => {
        const r = searchDialog.getBoundingClientRect();
        if (
          event.target === searchDialog &&
          (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom)
        ) {
          searchDialog.close();
        }
      });
      searchDialog.addEventListener('close', () => {
        if (!searchJumped) {
          searchOpener?.focus({ preventScroll: true });
        }
      });

      document.addEventListener('keydown', event => {
        const isModK = (event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'k';
        const isSlash = slashEnabled && event.key === '/' && !event.ctrlKey && !event.metaKey && !event.altKey;
        if (!isModK && !isSlash) return;
        const active = document.activeElement;
        if (isSlash && active && (active.matches('input, textarea, select') || active.isContentEditable)) return;
        if (figureDialog?.open || searchDialog.open) return;
        event.preventDefault();
        openSearch(active || searchBtn);
      });
    }
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }
})();
