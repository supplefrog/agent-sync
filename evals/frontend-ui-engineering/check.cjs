// Run from a project with Playwright installed. No web server or live account.
const assert = require('node:assert/strict')
const path = require('node:path')
const { pathToFileURL } = require('node:url')
const { chromium } = require(require.resolve('playwright', { paths: [process.cwd()] }))
// Only the briefs whose interaction is written below; any other name would pass without one.
const cases = ['notes', 'pier', 'loom', 'brine']

const [name, input, output] = process.argv.slice(2)
if (!cases.includes(name) || !input || !output) {
  throw Error('Usage: node check.cjs notes|pier|loom|brine <input directory> <proof directory>')
}

async function exercise(page, capture) {
  const visible = selector => page.locator(selector + ':visible').first()
  const ui = id => visible(`[data-testid="${id}"]`)
  async function verify(el, value) {
    await el.filter({ hasText: value }).waitFor()
    assert.equal((await el.innerText()).trim().replace(/\s+/g, ' ').toLowerCase(), value.toLowerCase())
  }
  if (name === 'notes') {
    const primary = visible('[data-try]')
    await primary.click()
    await visible('[data-undo]').waitFor()
    await capture()
    await visible('[data-undo]').click()
    await primary.click({ trial: true })
  }
  if (name === 'pier') {
    const select = n => visible(`[data-act="${n}"]`).click()
    const pick = visible('[data-pick]')
    async function state(n, selected) {
      await verify(visible('[data-count]'), String(n))
      assert.equal(await pick.getAttribute('aria-pressed'), String(selected))
    }
    await select(3)
    await state(0, false)
    await pick.click()
    await state(1, true)
    await capture()
    await select(1)
    await state(1, false)
    await pick.click()
    await state(2, true)
    await page.reload()
    await select(3)
    await state(2, true)
    await pick.click()
    await state(1, false)
    await select(1)
    await state(1, true)
    await pick.click()
    await state(0, false)
  }
  if (name === 'loom') {
    const order = ui('order')
    await verify(order, 'No samples selected')
    for (const [id, expected] of [
      ['foam', 'Foam · €6'], ['silt', 'Silt + Foam · €12'],
      ['foam', 'Silt · €6'], ['silt', 'No samples selected'],
    ]) {
      await ui(id).click()
      await verify(order, expected)
      if (expected.includes('+')) await capture()
    }
  }
  if (name === 'brine') {
    async function score(choir, playing) {
      await verify(ui('tuba-score'), 'Tuba: 1')
      await verify(ui('drums-score'), 'Drums: 3')
      await verify(ui('choir-score'), 'Choir: ' + choir)
      const button = ui('transport')
      await button.filter({ hasText: playing ? 'Stop' : 'Play' }).waitFor()
      assert.doesNotMatch(await button.innerText(), playing ? /\bplay\b/i : /\bstop\b/i)
    }
    await score('off', false)
    await ui('choir-4').click()
    await score('4', false)
    await ui('transport').click()
    await score('4', true)
    await ui('choir-2').click()
    await score('2, 4', true)
    await capture()
    await ui('transport').click()
    await score('2, 4', false)
    await ui('choir-4').click()
    await score('2', false)
    await ui('choir-2').click()
    await score('off', false)
  }
}

async function probe(browser, design, width, height) {
  const page = await browser.newPage({
    viewport: { width, height }, hasTouch: width <= 390,
    reducedMotion: width === 1440 ? 'no-preference' : 'reduce',
  })
  const errors = []
  page.setDefaultTimeout(5000)
  page.on('pageerror', e => errors.push(e.message))
  await page.route(/^https?:/, route => {
    errors.push('External dependency: ' + route.request().url())
    return route.abort()
  })
  async function fit() {
    const excess = await page.evaluate(() => {
      const doc = document.documentElement
      return doc.scrollWidth - doc.clientWidth
    })
    assert.ok(excess <= 0, `Horizontal overflow: ${excess}px`)
  }
  async function capture(state) {
    await page.evaluate(() => document.fonts.ready)
    await page.waitForTimeout(width === 1440 ? 1250 : 320)
    await fit()
    return page.screenshot({ path: path.join(output, `${design || name}-${width}-${state}.png`) })
  }
  try {
    const file = path.resolve(input, design, 'index.html')
    await page.goto(pathToFileURL(file).href)
    const before = await capture('open')
    if (width === 1280 || width === 390) {
      await exercise(page, async () => {
        const after = await capture('action')
        assert.ok(!before.equals(after), 'Action produced identical pixels')
      })
      await fit()
    }
    assert.deepEqual(errors, [])
  } finally {
    await page.close()
  }
}

async function main() {
  const browser = await chromium.launch({ channel: process.env.CHROME_CHANNEL || 'chrome' })
  try {
    for (const design of name === 'notes' ? ['1','2','3','4','5'] : ['']) {
      for (const [w,h] of [[1280,800],[390,844],[640,400],[320,700],[1440,960]]) {
        try {
          await probe(browser, design, w, h)
        } catch (error) {
          console.error(name, design, w, error.message)
          process.exitCode = 1
        }
      }
    }
  } finally {
    await browser.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
