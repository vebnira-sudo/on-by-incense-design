import json, re, time
from pathlib import Path
from playwright.sync_api import sync_playwright

base = 'http://127.0.0.1:8000'
out_dir = Path('tmp/homepage-review')
out_dir.mkdir(parents=True, exist_ok=True)
raw = __import__('urllib.request', fromlist=['urlopen']).urlopen(base + '/index.html').read().decode('utf-8')
hero_tag = re.search(r'<img\b(?=[^>]*\bid="hero-image")[^>]*>', raw, re.S)
initial = {
    'hero_img_tag': hero_tag.group(0) if hero_tag else None,
    'announcement_in_initial_html': 'Furniture for your home and workspace' in raw,
    'admin_in_static_html': 'Admin login' in raw,
    'hero_background_rules': re.findall(r'\.home\s+\.hero\s*\{[^}]*background[^;]*;', Path('css/index.css').read_text(encoding='utf-8')),
}
assert hero_tag and not re.search(r'\bsrc\s*=', hero_tag.group(0), re.I), 'Initial HTML has a default hero image.'
assert not initial['announcement_in_initial_html'], 'Old announcement text remains in served HTML.'
print('INITIAL_HTML', json.dumps(initial, ensure_ascii=False))

errors = []
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(viewport={'width': 1440, 'height': 1000})
    page = context.new_page()
    cdp = context.new_cdp_session(page)
    cdp.send('Network.enable')
    cdp.send('Network.setCacheDisabled', {'cacheDisabled': True})
    cdp.send('Network.emulateNetworkConditions', {
        'offline': False, 'latency': 180, 'downloadThroughput': 1000000,
        'uploadThroughput': 300000, 'connectionType': 'cellular3g'
    })
    cache_rows = []
    cdp.on('Network.responseReceived', lambda e: cache_rows.append({
        'url': e['response'].get('url',''),
        'status': e['response'].get('status'),
        'fromDiskCache': e['response'].get('fromDiskCache'),
        'fromServiceWorker': e['response'].get('fromServiceWorker'),
        'encodedDataLength': e['response'].get('encodedDataLength'),
    }) if '/images/homepage/' in e['response'].get('url','') else None)
    errors = []
    page.on('pageerror', lambda exc: errors.append(str(exc)))
    page.on('console', lambda msg: errors.append('console.error: ' + msg.text) if msg.type == 'error' and 'net::ERR_NAME_NOT_RESOLVED' not in msg.text else None)
    page.goto(base + '/index.html', wait_until='domcontentloaded', timeout=30000)
    loading = page.evaluate('''() => {
      const img = document.querySelector('#hero-image');
      const art = document.querySelector('#hero-art');
      return {src: img?.getAttribute('src'), loaded: img?.classList.contains('is-loaded'),
        bg: getComputedStyle(art).backgroundColor, backgroundImage: getComputedStyle(art).backgroundImage,
        artBox: art?.getBoundingClientRect().toJSON()};
    }''')
    page.screenshot(path=str(out_dir / 'desktop-loading.png'))
    page.wait_for_function("document.querySelector('#hero-image')?.classList.contains('is-loaded')", timeout=30000)
    page.wait_for_function("document.querySelectorAll('#home-featured .product-card').length > 0", timeout=30000)
    cdp.send('Network.emulateNetworkConditions', {'offline':False,'latency':0,'downloadThroughput':-1,'uploadThroughput':-1,'connectionType':'none'})
    page.screenshot(path=str(out_dir / 'desktop-loaded.png'))
    page.locator('#home-featured-section').scroll_into_view_if_needed()
    page.wait_for_function("[...document.querySelectorAll('#home-featured .product-photo')].every(e=>!e.currentSrc.startsWith(location.origin + '/images/') || (e.complete && e.naturalWidth>0))", timeout=30000)
    page.screenshot(path=str(out_dir / 'desktop-products.png'))
    desktop = page.evaluate('''() => {
      const rect = (el) => el ? (()=>{const r=el.getBoundingClientRect();return {x:+r.x.toFixed(1),y:+r.y.toFixed(1),width:+r.width.toFixed(1),height:+r.height.toFixed(1)}})() : null;
      const img = document.querySelector('#hero-image');
      const h = document.querySelector('#site-header');
      const b = document.querySelector('#hero-primary-cta');
      const order = [...document.querySelectorAll('main > section')].filter(el=>!el.classList.contains('hidden') && getComputedStyle(el).display!=='none').map(el=>el.id || el.className.split(' ')[0]);
      const grids = [...document.querySelectorAll('.home .product-grid')].map(grid=>({id:grid.id,columns:getComputedStyle(grid).gridTemplateColumns, count:grid.children.length, sectionHidden:grid.closest('section')?.classList.contains('hidden')}));
      const cards = [...document.querySelectorAll('#home-featured .product-card')].map(card=>({name:card.querySelector('h3')?.innerText, src:card.querySelector('.product-photo')?.currentSrc, natural:[card.querySelector('.product-photo')?.naturalWidth,card.querySelector('.product-photo')?.naturalHeight], fit:getComputedStyle(card.querySelector('.product-photo')).objectFit, image:rect(card.querySelector('.product-visual')), title:rect(card.querySelector('h3')), price:rect(card.querySelector('.product-price-row')), actions:rect(card.querySelector('.product-card-actions'))}));
      const admin=document.querySelector('#site-footer a[href="/admin.html"]');
      return {hero:{src:img?.currentSrc, expected:img?.dataset.expectedSrc, loaded:img?.classList.contains('is-loaded'), opacity:getComputedStyle(img).opacity, fit:getComputedStyle(img).objectFit, art:rect(document.querySelector('#hero-art')), background:getComputedStyle(document.querySelector('.hero')).backgroundImage}, header:{rect:rect(h),logo:rect(h?.querySelector('.brand img')),brand:rect(h?.querySelector('.brand-copy strong')),taglineDisplay:getComputedStyle(h?.querySelector('.brand-copy small')).display,cart:rect(h?.querySelector('#cart-open')),menu:rect(h?.querySelector('#menu-toggle')),announcement:!!document.querySelector('.announcement-bar')}, cta:{background:getComputedStyle(b).backgroundColor,color:getComputedStyle(b).color,text:b.innerText}, colors:{page:getComputedStyle(document.body).backgroundColor,category:getComputedStyle(document.querySelector('#categories')).backgroundColor,product:getComputedStyle(document.querySelector('#home-featured-section')).backgroundColor,card:getComputedStyle(document.querySelector('.product-card')).backgroundColor,primaryText:getComputedStyle(document.querySelector('.product-card')).color}, order, grids, cards, discount:{hidden:document.querySelector('#home-auto-discount').classList.contains('hidden'),text:document.querySelector('#home-auto-discount').innerText}, footerAdmin:admin?.getAttribute('href'), announcementText:document.body.innerText.includes('Furniture for your home and workspace')};
    }''')
    # Warm the image cache, then make a throttled refresh.
    cdp.send('Network.setCacheDisabled', {'cacheDisabled': False})
    page.reload(wait_until='domcontentloaded', timeout=30000)
    cached_loading = page.evaluate("""() => ({src:document.querySelector('#hero-image')?.getAttribute('src'),loaded:document.querySelector('#hero-image')?.classList.contains('is-loaded'),bg:getComputedStyle(document.querySelector('#hero-art')).backgroundColor})""")
    page.screenshot(path=str(out_dir / 'desktop-cached-refresh-loading.png'))
    page.wait_for_function("document.querySelector('#hero-image')?.classList.contains('is-loaded')", timeout=30000)
    page.wait_for_function("document.querySelectorAll('#home-featured .product-card').length > 0", timeout=30000)
    page.locator('#home-featured-section').scroll_into_view_if_needed()
    page.wait_for_function("[...document.querySelectorAll('#home-featured .product-photo')].every(e=>!e.currentSrc.startsWith(location.origin + '/images/') || (e.complete && e.naturalWidth>0))", timeout=30000)
    cdp.send('Network.emulateNetworkConditions', {'offline':False,'latency':220,'downloadThroughput':750000,'uploadThroughput':250000,'connectionType':'cellular3g'})
    page.reload(wait_until='domcontentloaded', timeout=30000)
    cached_loading = page.evaluate("""() => ({src:document.querySelector('#hero-image')?.getAttribute('src'),loaded:document.querySelector('#hero-image')?.classList.contains('is-loaded'),bg:getComputedStyle(document.querySelector('#hero-art')).backgroundColor})""")
    page.screenshot(path=str(out_dir / 'desktop-cached-refresh-loading.png'))
    page.wait_for_function("document.querySelector('#hero-image')?.classList.contains('is-loaded')", timeout=30000)
    page.wait_for_function("document.querySelectorAll('#home-featured .product-card').length > 0", timeout=30000)
    cached_loaded = page.evaluate("""() => ({src:document.querySelector('#hero-image')?.currentSrc, loaded:document.querySelector('#hero-image')?.classList.contains('is-loaded'), timing:performance.getEntriesByName(document.querySelector('#hero-image')?.currentSrc).map(x=>({transferSize:x.transferSize, encodedBodySize:x.encodedBodySize, duration:x.duration}))})""")
    # Mobile check at exactly 390 CSS pixels.
    page.set_viewport_size({'width':390,'height':844})
    page.evaluate('window.scrollTo(0,0)')
    page.wait_for_timeout(200)
    page.screenshot(path=str(out_dir / 'mobile-390.png'))
    mobile = page.evaluate('''() => {
      const r=(e)=>{if(!e)return null;const x=e.getBoundingClientRect();return {x:+x.x.toFixed(1),right:+x.right.toFixed(1),width:+x.width.toFixed(1),height:+x.height.toFixed(1)}};
      const h=document.querySelector('#site-header'), img=document.querySelector('#hero-image'), brand=h?.querySelector('.brand'), cart=h?.querySelector('#cart-open'), menu=h?.querySelector('#menu-toggle'), cta=document.querySelector('#hero-primary-cta');
      return {viewport:innerWidth, docWidth:document.documentElement.scrollWidth, header:{logo:r(brand?.querySelector('img')),brand:r(brand),wordmark:r(brand?.querySelector('strong')),taglineDisplay:getComputedStyle(brand?.querySelector('small')).display,cart:r(cart),menu:r(menu)}, hero:{src:img?.currentSrc, loaded:img?.classList.contains('is-loaded'), art:r(document.querySelector('#hero-art')),fit:getComputedStyle(img).objectFit, cta:r(cta)}, categoryGrid:{columns:getComputedStyle(document.querySelector('.category-grid')).gridTemplateColumns, card:r(document.querySelector('.category-tile'))}, discountHidden:document.querySelector('#home-auto-discount').classList.contains('hidden')};
    }''')
    page.locator('#home-featured-section').scroll_into_view_if_needed()
    page.wait_for_function("[...document.querySelectorAll('#home-featured .product-photo')].every(e=>!e.currentSrc.startsWith(location.origin + '/images/') || (e.complete && e.naturalWidth>0))", timeout=30000)
    page.wait_for_timeout(400)
    page.screenshot(path=str(out_dir / 'mobile-390-products.png'))
    page.locator('#home-more-section').scroll_into_view_if_needed()
    page.wait_for_function("[...document.querySelectorAll('#home-more .product-photo')].every(e=>!e.currentSrc.startsWith(location.origin + '/images/') || (e.complete && e.naturalWidth>0))", timeout=30000)
    page.wait_for_timeout(300)
    page.screenshot(path=str(out_dir / 'mobile-390-more-products.png'))
    mobile_cards=page.evaluate('''() => ({columns:getComputedStyle(document.querySelector('#home-featured')).gridTemplateColumns, cards:[...document.querySelectorAll('#home-featured .product-card')].map(c=>({name:c.querySelector('h3')?.innerText,frame:c.querySelector('.product-visual')?.getBoundingClientRect().toJSON(),objectFit:getComputedStyle(c.querySelector('.product-photo')).objectFit,natural:[c.querySelector('.product-photo').naturalWidth,c.querySelector('.product-photo').naturalHeight],titleHeight:c.querySelector('h3')?.getBoundingClientRect().height,priceHeight:c.querySelector('.product-price-row')?.getBoundingClientRect().height,actionsHeight:c.querySelector('.product-card-actions')?.getBoundingClientRect().height}))})''')
    report={'loading_frame':loading,'desktop':desktop,'cached_refresh_loading':cached_loading,'cached_refresh_loaded':cached_loaded,'hero_cache_events':cache_rows,'mobile':mobile,'mobile_cards':mobile_cards,'more_cards':page.evaluate("""() => [...document.querySelectorAll('#home-more .product-card')].map(c=>({id:c.querySelector('[data-add-to-cart]')?.dataset.addToCart,name:c.querySelector('h3')?.innerText,natural:[c.querySelector('.product-photo')?.naturalWidth,c.querySelector('.product-photo')?.naturalHeight],fit:getComputedStyle(c.querySelector('.product-photo')).objectFit}))"""),'browser_errors':errors}
    print('BROWSER_REVIEW',json.dumps(report,ensure_ascii=True))
    print('SCREENSHOTS',str(out_dir.resolve()))
    browser.close()

assert loading['src'] is None and loading['bg'] == 'rgb(37, 35, 31)', 'Cold first frame was not the charcoal placeholder.'
assert desktop['hero']['loaded'] and desktop['hero']['fit']=='contain', 'Admin-selected hero did not load fully.'
assert desktop['discount']['hidden'], 'Disabled offer should stay hidden.'
assert not desktop['announcement'] and not desktop['announcementText'], 'Removed announcement reappeared.'
assert desktop['footerAdmin']=='/admin.html', 'Footer login route changed.'
assert len(desktop['cards']) >= 3, 'Featured furniture failed to render.'
assert mobile['viewport']==390 and mobile['docWidth']==390, 'Mobile layout overflows horizontally.'
assert mobile['header']['taglineDisplay']=='none', 'Mobile header tagline should be hidden.'
assert mobile_cards['columns'].count(' ') >= 1 and len(mobile_cards['cards']) >= 2, 'Mobile product grid is not 2 columns.'
assert all(c['objectFit']=='contain' for c in mobile_cards['cards']), 'Product photos are being cropped.'
assert not errors, 'Browser JavaScript errors occurred: ' + repr(errors)

