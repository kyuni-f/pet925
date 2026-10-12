// --- 状態管理 ---

// マスターデータが存在しない場合の空オブジェクト初期化（エラー防止）
if (typeof categoryMaster === 'undefined') window.categoryMaster = {};
if (typeof tagMaster === 'undefined') window.tagMaster = {};
if (typeof tagKeywords === 'undefined') window.tagKeywords = {}; // tagKeywordsはrules.csvから生成
if (typeof keyword_chips === 'undefined') window.keyword_chips = [];

// --- アフィリエイト設定（ご自身のIDに書き換えてください） ---
// もしもアフィリエイトでAmazon, 楽天, Yahoo!ショッピングを一括管理
const AFFILIATE_CONFIG = {
    shopAid: {
        amazon: "",     // Amazonの提携が取り消されたため空に
        rakuten: "", // 楽天の提携が取り消されたため空に
        yahoo: ""    // Yahooの提携が取り消されたため空に
    },
    shopPid: {
        amazon: "",     // Amazonの提携が取り消されたため空に
        rakuten: "",  // 楽天の提携が取り消されたため空に
        yahoo: ""   // Yahooの提携が取り消されたため空に
    },
    shopPcid: {
        amazon: "",     // Amazonの提携が取り消されたため空に
        rakuten: "",   // 楽天の提携が取り消されたため空に
        yahoo: ""    // Yahooの提携が取り消されたため空に
    },
    shopPlid: {
        amazon: "",     // Amazonの提携が取り消されたため空に
        rakuten: "",   // 楽天の提携が取り消されたため空に
        yahoo: ""   // Yahooの提携が取り消されたため空に
    },
};

let activeFilters = {};
let activeKind = ''; // 開いている種類枠（お悩み / ケア / お出かけ）。共通枠 animal/age は含めない
let searchInputDebounceTimer = null; // 検索入力専用のデバウンスタイマー
let analyticsDebounceTimer = null; // アナリティクス送信用のデバウンスタイマー
let lastRenderStateKey = ""; // 重複描画防止用のキー
let currentTotalMatchCount = 0; // 最新の検索結果件数を保持
let tagLookupMap = {}; 
let favorites = JSON.parse(localStorage.getItem('pet925_favs') || '[]');
let visibleChipsInResults = new Set(); // 結果画面で表示し続けるチップのキー管理
let showFavoritesOnly = false;
let searchWorker = null; 
let isWorkerReady = false; 

let visibleCount = 20; 
const PAGE_SIZE = 20;  

function loadMore() { // 「さらに表示」ボタン：表示件数を増やして再描画
    visibleCount += PAGE_SIZE;
    trackEvent('Navigation', 'load_more', visibleCount);
    render(false);
}

function updateFavoriteButtonUI() { // お気に入りボタン（検索・結果両方）の件数バッジを更新
    const favCount = favorites.length;

    // 結果画面のお気に入りボタン
    const favFilterBtnResults = document.getElementById('fav-filter-btn');
    if (favFilterBtnResults) {
        favFilterBtnResults.classList.toggle('active', showFavoritesOnly);
        favFilterBtnResults.innerHTML = `お気に入り <span style="color:#ff4757">❤</span> <span style="margin-left:5px; opacity:0.8; font-size:0.9em;">(${favCount})</span>`;
    }
    // 検索画面のお気に入りボタン
    const favFilterBtnSearch = document.getElementById('fav-filter-btn-search-screen');
    if (favFilterBtnSearch) {
        favFilterBtnSearch.classList.toggle('active', showFavoritesOnly);
        favFilterBtnSearch.innerHTML = `お気に入り <span style="color:#ff4757">❤</span> <span style="margin-left:5px; opacity:0.8; font-size:0.9em;">(${favCount})</span>`;
    }
}

function showResults() { // 検索画面から結果画面へ切り替え
    document.body.classList.add('state-results');
    window.scrollTo({ top: 0, behavior: 'auto' });
    
    // 結果画面に入る瞬間のフィルター状態を「表示対象」として登録
    visibleChipsInResults.clear();
    for (const [cat, val] of Object.entries(activeFilters)) {
        const values = Array.isArray(val) ? val : (val !== 'all' ? [val] : []);
        values.forEach(v => visibleChipsInResults.add(`${cat}:${v}`));
    }
    const searchVal = document.getElementById('search-input').value.trim();
    if (searchVal) visibleChipsInResults.add(`q:${searchVal}`);

    trackEvent('Navigation', 'show_results', 'click');
    render(false);
}

function backToSearch() { // 結果画面から検索画面へ戻る
    document.body.classList.remove('state-results');
    window.scrollTo({ top: 0, behavior: 'auto' });
    // 検索画面に戻る際、お気に入りフィルターが有効であれば解除する
    if (showFavoritesOnly) {
        showFavoritesOnly = false;
    }
    // 検索入力欄が空でフィルターも適用されていない場合、URLからクエリパラメータをクリアする
    const searchVal = document.getElementById('search-input').value.trim();
    const defaultKind = getDefaultKindCategory(typeof tagMaster !== 'undefined' ? tagMaster : {});
    const hasActiveFilters = Object.values(activeFilters).some(val => (Array.isArray(val) && val.length > 0) || (typeof val === 'string' && val !== 'all'))
        || (activeKind && activeKind !== defaultKind);
    if (!searchVal && !hasActiveFilters) {
        history.replaceState(null, '', window.location.pathname);
    }
    render(false);
}

const isMulti = (cat) => categoryMaster[cat] ? categoryMaster[cat].multi : false;
const getDefaultFilterValue = (cat) => isMulti(cat) ? [] : "all";

const getTagLookup = () => { // タグのIDから日本語名を取得するための逆引きマップを作成
    const lookup = {};
    if (typeof tagMaster !== 'undefined') {
        Object.values(tagMaster).forEach(group => {
            Object.assign(lookup, group);
        });
    }
    return lookup;
};

/**
 * お気に入りの登録・解除を切り替える（localStorageへの永続化まで行う）。
 * @param {string} id 商品の一意なID（JANコード優先、なければブランドID+商品名ハッシュ）
 * @param {string} nameForLog GA4イベント送信用の商品名
 * @param {HTMLElement} [btnElement] クリックされたボタン要素（渡された場合、全画面再描画せずボタンの見た目だけ更新する）
 */
function toggleFavorite(id, nameForLog, btnElement) { // お気に入りの登録・解除を切り替え
    const index = favorites.indexOf(id);
    let isFav = false;
    if (index > -1) {
        favorites.splice(index, 1);
        trackEvent('Favorites', 'remove', nameForLog);
        isFav = false;
    } else {
        favorites.push(id);
        trackEvent('Favorites', 'add', nameForLog);
        isFav = true;
    }
    localStorage.setItem('pet925_favs', JSON.stringify(favorites));
    updateFavoriteButtonUI();

    // 全画面再描画を避け、ボタンの状態だけを直接書き換える（UX向上と無駄な画像ロード防止）
    if (btnElement) {
        btnElement.classList.toggle('active', isFav);
        btnElement.innerHTML = isFav ? '❤' : '♡';
        btnElement.setAttribute('data-tooltip', isFav ? 'お気に入りから削除' : 'お気に入りに追加');
        btnElement.setAttribute('aria-label', isFav ? 'お気に入りから削除' : 'お気に入りに追加');
    }

    // 「お気に入り限定表示」モードの時だけは、カードが消える必要があるため再描画する
    if (showFavoritesOnly) {
        render(false);
        return;
    }
}

function clearAllFavorites() { // お気に入り一括解除の確認モーダルを表示
    if (favorites.length === 0) return;
    document.getElementById('fav-modal-overlay').style.display = 'flex';
}

function closeFavModal() { // お気に入り一括解除の確認モーダルを閉じる
    document.getElementById('fav-modal-overlay').style.display = 'none';
}

function executeClearAllFavorites() { // お気に入りを実際にすべて削除
    favorites.length = 0; // 配列の中身を空にする（再代入によるエラーを防止）
    localStorage.setItem('pet925_favs', JSON.stringify(favorites));
    updateFavoriteButtonUI();
    trackEvent('Favorites', 'clear_all', 'all');
    closeFavModal();
    // 全削除した後は「お気に入りフィルター」を解除して通常表示に戻す
    showFavoritesOnly = false;
    render(false);
}

function openImageModal(src, alt) { // 商品画像の拡大モーダルを開く
    const overlay = document.getElementById('image-modal-overlay');
    const img = document.getElementById('modal-expanded-img');
    img.src = src;
    img.alt = alt;
    overlay.style.display = 'flex';
    trackEvent('UI', 'image_expand', alt);
}

function closeImageModal() { // 商品画像の拡大モーダルを閉じる
    document.getElementById('image-modal-overlay').style.display = 'none';
}

function openLegalModal() {
    const overlay = document.getElementById('legal-modal-overlay');
    if (overlay) overlay.style.display = 'flex';
    setupContactForm();
    trackEvent('UI', 'legal_open', 'click');
}

function setupContactForm() {
    const form = document.getElementById('contact-form');
    if (!form || form.dataset.ready) return;

    const statusEl = document.getElementById('contact-form-status');
    const submitBtn = form.querySelector('.contact-submit');
    const formId = (typeof FORMSPREE_FORM_ID !== 'undefined') ? String(FORMSPREE_FORM_ID).trim() : '';

    if (!formId || !/^[A-Za-z0-9]+$/.test(formId)) {
        if (submitBtn) submitBtn.disabled = true;
        if (statusEl) statusEl.textContent = '問い合わせフォームは準備中です。';
        form.dataset.ready = 'true';
        return;
    }

    form.dataset.ready = 'true';
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (form.querySelector('[name="_gotcha"]')?.value) return;

        const email = form.querySelector('[name="email"]')?.value.trim() || '';
        const message = form.querySelector('[name="message"]')?.value.trim() || '';
        if (!email || !message) {
            if (statusEl) statusEl.textContent = 'メールアドレスと内容を入力してください。';
            return;
        }

        if (submitBtn) submitBtn.disabled = true;
        if (statusEl) statusEl.textContent = '送信中...';

        try {
            const resp = await fetch('https://formspree.io/f/' + formId, {
                method: 'POST',
                headers: {
                    'Accept': 'application/json',
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({
                    email,
                    message,
                    _subject: 'pet925 掲載停止のご依頼'
                })
            });
            if (resp.ok) {
                form.reset();
                if (statusEl) statusEl.textContent = '送信しました。ご連絡ありがとうございました。';
                trackEvent('UI', 'contact_form_submit', 'success');
            } else {
                if (statusEl) statusEl.textContent = '送信に失敗しました。時間をおいて再度お試しください。';
                trackEvent('UI', 'contact_form_submit', 'error');
            }
        } catch (e) {
            if (statusEl) statusEl.textContent = '送信に失敗しました。通信環境をご確認ください。';
            trackEvent('UI', 'contact_form_submit', 'error');
        } finally {
            if (submitBtn) submitBtn.disabled = false;
        }
    });
}

function closeLegalModal() { // 規約モーダルを閉じる
    const overlay = document.getElementById('legal-modal-overlay');
    if (overlay) overlay.style.display = 'none';
}

/**
 * もしもアフィリエイトの計測URLでラップする（IDが未設定なら元のURLをそのまま返す）。
 * @param {'amazon'|'rakuten'|'yahoo'} shopKey AFFILIATE_CONFIGのキー
 * @param {string} targetUrl 実際の遷移先URL
 * @returns {string}
 */
function getMoshimoUrl(shopKey, targetUrl) {
    // IDを文字列として取得し、念のため余計な空白を削除（.trim()）
    const aid = String(AFFILIATE_CONFIG.shopAid[shopKey] || '').trim();
    const pid = String(AFFILIATE_CONFIG.shopPid[shopKey] || '').trim();
    const pcid = String(AFFILIATE_CONFIG.shopPcid[shopKey] || '').trim();
    const plid = String(AFFILIATE_CONFIG.shopPlid?.[shopKey] || '').trim();

    if (!aid || !pid || !pcid) return targetUrl; // IDが不足していればそのままのURLを返す
    
    let moshimoUrl = `https://af.moshimo.com/af/c/click?a_id=${aid}&p_id=${pid}&pc_id=${pcid}`;
    if (plid) moshimoUrl += `&pl_id=${plid}`;
    moshimoUrl += `&url=${encodeURIComponent(targetUrl)}`;
    
    return moshimoUrl;
}

function toggleFavFilter() { // 「お気に入り商品のみ表示」モードを切り替え
    showFavoritesOnly = !showFavoritesOnly;
    updateFavoriteButtonUI();
    // お気に入りボタンを押した時、もし検索画面にいたら結果画面へ切り替える
    if (showFavoritesOnly && !document.body.classList.contains('state-results')) {
        showResults();
    }
    render(false);
}

function toggleDescription(button) {
    const parentP = button.closest('p');
    const shortDesc = parentP.querySelector('.short-desc');
    const fullDesc = parentP.querySelector('.full-desc');
    if (shortDesc.style.display === 'none') {
        shortDesc.style.display = 'inline';
        fullDesc.style.display = 'none';
        button.textContent = '続きを読む';
    } else {
        shortDesc.style.display = 'none';
        fullDesc.style.display = 'inline';
        button.textContent = '閉じる';
    }
}

function escapeCardText(str) {
    return String(str || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

function condChipLabel(tagKey) {
    const raw = tagLookupMap[tagKey] || tagKey;
    const parts = String(raw).match(/(.+)\s*\((.+)\)/);
    if (!parts) return escapeCardText(raw);
    return `<span class="tag-jp">${escapeCardText(parts[1].trim())}</span><span class="tag-en">${escapeCardText(parts[2].trim())}</span>`;
}

/**
 * カードのキーワードは keyword_chips.csv だけ。
 * 名前・ブランド・説明のどれかにその語があれば出す。
 * aliases.csv と rules.csv は検索用で、カードには出さない。
 * 同じ文に短い語と長い語が両方当たるときは、長い方だけ出す。
 */
function collectHitKeywords(item) {
    const hay = normalize(`${item.name || ''} ${item.brand && item.brand !== '#' ? item.brand : ''} ${item.desc || ''}`);
    const rows = (typeof keyword_chips !== 'undefined' && Array.isArray(keyword_chips)) ? keyword_chips : [];
    const hits = [];
    rows.forEach(row => {
        const kw = row && row.keyword ? String(row.keyword).trim() : '';
        if (!kw || hay.indexOf(normalize(kw)) === -1) return;
        hits.push(kw);
    });
    return hits.filter((a, i, arr) => {
        const na = normalize(a);
        return !arr.some((b, j) => j !== i && normalize(b) !== na && normalize(b).indexOf(na) !== -1);
    });
}

function renderCardDescHtml(desc) {
    const fullDesc = escapeCardText(desc || '');
    const TRUNCATE_LENGTH = 150;
    if (!fullDesc) return '';
    if (fullDesc.length > TRUNCATE_LENGTH) {
        const displayDesc = fullDesc.substring(0, TRUNCATE_LENGTH) + '...';
        return `<p class="description is-long">
                    <span class="short-desc">${displayDesc}</span>
                    <span class="full-desc" style="display:none;">${fullDesc}</span>
                    <button class="read-more-btn" onclick="toggleDescription(this)">続きを読む</button>
                </p>`;
    }
    return `<p class="description">${fullDesc}</p>`;
}

function renderCardTagListHtml(item) {
    const condTags = (item.tags || []).filter(t => tagMaster.cond && tagMaster.cond[t]);
    const tagChips = condTags.map(t => `<span class="tag">${condChipLabel(t)}</span>`).join('');
    const keywords = collectHitKeywords(item);
    const kwHtml = keywords.length
        ? `<div class="keyword-box"><span class="tag-keyword-label">キーワード</span><div class="keyword-chips">${keywords.map(k => `<span class="tag tag-keyword">${escapeCardText(k)}</span>`).join('')}</div></div>`
        : '';
    return `<div class="card-tags"><div class="tag-list">${tagChips}</div>${kwHtml}</div>`;
}

function trackEvent(category, action, label, extraParams = {}) { // Google Analytics (GA4) にイベントを送信
    if (location.hostname === 'localhost' || location.hostname === '127.0.0.1') {
        console.log(`[Analytics] ${category} > ${action}: ${label}`);
    }
    if (window.gtag) {
        const eventName = (category + '_' + action).toLowerCase();
        gtag('event', eventName, Object.assign({
            'item_label': label
        }, extraParams));
    }
}

function updateURLAndGA4() { // URLパラメータの更新とページビューの計測
    const params = new URLSearchParams();
    const searchVal = document.getElementById('search-input').value.trim();
    if (searchVal) params.set('q', searchVal);

    const defaultKind = getDefaultKindCategory(typeof tagMaster !== 'undefined' ? tagMaster : {});
    if (activeKind && activeKind !== defaultKind) params.set('kind', activeKind);

    for (const cat in activeFilters) {
        const val = activeFilters[cat];
        if (Array.isArray(val) && val.length > 0) {
            params.set(cat, val.join(','));
        } else if (typeof val === 'string' && val !== 'all') {
            params.set(cat, val);
        }
    }

    const newRelativePathQuery = window.location.pathname + (params.toString() ? '?' + params.toString() : '');
    history.replaceState(null, '', newRelativePathQuery);
    
    // アナリティクス送信をデバウンス（入力停止から2秒後に送信）
    clearTimeout(analyticsDebounceTimer);
    analyticsDebounceTimer = setTimeout(() => {
        const currentSearchVal = document.getElementById('search-input').value.trim();
        if (currentSearchVal) {
            // 0件だった場合の記録（2秒待つことで、入力途中の送信を抑制しつつ、確定した0件を拾う）
            if (currentTotalMatchCount === 0 && !showFavoritesOnly) {
                const filterInfo = Object.entries(activeFilters)
                    .filter(([_, val]) => (Array.isArray(val) && val.length > 0) || (typeof val === 'string' && val !== 'all'))
                    .map(([cat, val]) => `${cat}:${val}`).join(', ');
                // search_term を明示的に渡すことで、GA4の検索レポートで集計しやすくします
                trackEvent('Search', 'no_results', currentSearchVal, { 
                    'search_term': currentSearchVal,
                    'active_filters_custom': filterInfo 
                });
            } else {
                trackEvent('Search', 'success', currentSearchVal, {
                    'search_term': currentSearchVal
                });
            }
        }

        if (window.gtag) {
            gtag('event', 'page_view', {
                page_location: window.location.href,
                page_path: window.location.pathname + window.location.search,
                page_title: document.title
            });
        }
    }, 2000); // 2秒に延長して、より確実に入力停止を待つ
}

// normalize() は common.js（main.jsとsearch_worker.js共通）で定義されている

function initFilters() { // URLのパラメータからフィルター状態を初期化
    if (typeof tagMaster === 'undefined') return;
    const params = new URLSearchParams(window.location.search);
    if (params.has('q')) {
        document.getElementById('search-input').value = params.get('q');
    }
    const cats = Object.keys(tagMaster);
    for (const cat of cats) {
        if (params.has(cat)) {
            const val = params.get(cat);
            activeFilters[cat] = isMulti(cat) ? val.split(',') : val;
        } else {
            activeFilters[cat] = getDefaultFilterValue(cat);
        }
    }

    const kinds = getKindCategories(tagMaster);
    if (params.has('kind') && kinds.indexOf(params.get('kind')) !== -1) {
        activeKind = params.get('kind');
    } else {
        activeKind = kinds.find((k) => params.has(k) && params.get(k)) || getDefaultKindCategory(tagMaster);
    }
}

function toggleFilter(btn) { // フィルターボタンの選択・解除を切り替え
    const category = btn.getAttribute('data-cat');
    const value = btn.getAttribute('data-val');

    if (!isMulti(category)) {
        const isActive = btn.classList.contains('active');
        const allBtn = btn.parentElement.querySelector('[data-val="all"]');
        if (isActive && value !== 'all') {
            btn.classList.remove('active');
            activeFilters[category] = getDefaultFilterValue(category);
            allBtn.classList.add('active');
        } else {
            btn.parentElement.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            activeFilters[category] = value;
        }
    } else {
        if (value === 'all') {
            activeFilters[category] = [];
            btn.parentElement.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
        } else {
            const allBtn = btn.parentElement.querySelector('[data-val="all"]');
            if (activeFilters[category].includes(value)) {
                activeFilters[category] = activeFilters[category].filter(v => v !== value);
                btn.classList.remove('active');
            } else {
                activeFilters[category].push(value);
                btn.classList.add('active');
            }
            if (activeFilters[category].length === 0) allBtn.classList.add('active');
            else allBtn.classList.remove('active');
        }
    }

    // 解除直後の金枠残存を確実に防ぐため、非同期でフォーカスを強制解除
    setTimeout(() => btn.blur(), 50);

    trackEvent('Filter', 'select_tag', `${category}:${value}`);
    visibleCount = PAGE_SIZE;
    render(false);
}

function handleSearchInput() { // 検索入力時のデバウンス処理（入力停止から800ms後に実行）
    clearTimeout(searchInputDebounceTimer);
    searchInputDebounceTimer = setTimeout(() => {
        render(true);
    }, 800);
}

// Enterキーが押された時の処理：キーボードを閉じ、即座に検索
function handleSearchKeydown(event) {
    if (event.key === 'Enter') {
        event.target.blur(); // フォーカスを外してキーボードを閉じる
        clearTimeout(searchInputDebounceTimer); // 待機中のタイマーをキャンセル
        render(true); // 即座に検索実行
    }
}

function selectKind(cat) { // 種類枠を開いて、その種類の商品だけに切り替える
    activeKind = cat;
    getKindCategories(typeof tagMaster !== 'undefined' ? tagMaster : {}).forEach((k) => {
        if (k !== cat) activeFilters[k] = getDefaultFilterValue(k);
    });
    renderFilters();
    visibleCount = PAGE_SIZE;
    render(false);
    trackEvent('Filter', 'select_kind', cat);
}

function toggleGroupCollapse(header) { // 種類枠の見出し：押した枠を開いて種類を切り替える（共通枠は常に開いたまま）
    const group = header.parentElement;
    const cat = group.getAttribute('data-cat');
    if (!isKindCategory(cat) || cat === activeKind) return;
    selectKind(cat);
}

function clearAllFilters() {
    // クリックした「CLEAR ALL」ボタン自体のフォーカス枠を消す
    const activeEl = document.activeElement;
    if (activeEl && activeEl.tagName === 'BUTTON') {
        activeEl.blur();
    }
    for (const cat in activeFilters) {
        activeFilters[cat] = (typeof tagMaster !== 'undefined' && tagMaster[cat]) ? getDefaultFilterValue(cat) : "all";
    }
    activeKind = getDefaultKindCategory(typeof tagMaster !== 'undefined' ? tagMaster : {});
    renderFilters();
    visibleChipsInResults.clear();
    document.getElementById('search-input').value = '';
    document.querySelectorAll('.filter-btn').forEach(btn => {
        if (btn.getAttribute('data-val') === 'all') btn.classList.add('active');
        else btn.classList.remove('active');
    });
    trackEvent('Filter', 'clear_all', 'all');
    visibleCount = PAGE_SIZE;
    render(false);
}

function renderFilters() { // フィルターボタン一覧を画面に描画
    if (typeof tagMaster === 'undefined') return;
    const navContainer = document.getElementById('filter-nav-container');
    navContainer.innerHTML = '';

    const sortedCategories = sortFilterCategories(tagMaster, typeof categoryMaster !== 'undefined' ? categoryMaster : {});

    for (const category of sortedCategories) {
        const tags = tagMaster[category];
        const groupDiv = document.createElement('div');
        const isKind = isKindCategory(category);
        const isKindOpen = isKind && category === activeKind;
        groupDiv.className = 'filter-group' + (isKind && !isKindOpen ? ' collapsed' : '') + (isKindOpen ? ' is-kind-open' : '');
        groupDiv.setAttribute('data-cat', category);
        const catInfo = categoryMaster[category] || { jp: category, en: category.toUpperCase(), multi: false };
        if (catInfo.multi) groupDiv.setAttribute('data-multiselect', 'true');
        const isAllActive = catInfo.multi ? (!activeFilters[category] || activeFilters[category].length === 0) : (activeFilters[category] === 'all');
        const allActiveClass = isAllActive ? 'active' : '';
        const headerClick = isKind ? ' onclick="toggleGroupCollapse(this)"' : '';
        const collapseIcon = isKind ? '<span class="collapse-icon">▲</span>' : '';
        let html = `<div class="group-header"${headerClick}><span class="group-label-jp">${catInfo.jp}</span><span class="group-label-en">${catInfo.en}</span>${catInfo.multi ? '<span class="multi-badge">複数選択可</span>' : ''}${collapseIcon}</div><div class="filter-wrap-box" id="filter-${category}"><button class="filter-btn ${allActiveClass}" data-cat="${category}" data-val="all" onclick="toggleFilter(this)"><span class="btn-jp">すべて</span></button>`;
        for (const [tagKey, tagName] of Object.entries(tags)) {
            const isActive = Array.isArray(activeFilters[category]) ? activeFilters[category].includes(tagKey) : activeFilters[category] === tagKey;
            const parts = tagName.match(/(.+)\s*\((.+)\)/);
            const labelHtml = parts 
                ? `<span class="btn-jp">${parts[1]}</span><span class="btn-en">${parts[2]}</span>`
                : `<span class="btn-jp">${tagName}</span>`;
            html += `<button class="filter-btn ${isActive ? 'active' : ''}" data-cat="${category}" data-val="${tagKey}" onclick="toggleFilter(this)">${labelHtml}</button>`;
        }
        html += `</div>`;
        groupDiv.innerHTML = html;
        navContainer.appendChild(groupDiv);
    }
}

function renderActiveChips() { // 結果画面の「現在選択中の条件（チップ）」を描画
    const container = document.getElementById('active-chips-container');
    const searchVal = document.getElementById('search-input').value.trim();
    container.innerHTML = '';
    let hasActive = false;

    // 結果画面での「一時調整チップ」を一つずつ描画
    visibleChipsInResults.forEach(chipKey => {
        const [cat, val] = chipKey.split(':');
        let isActive = false;
        let label = '';
        let onClickAction = null;

        if (cat === 'q') {
            isActive = (searchVal === val);
            label = val;
            onClickAction = () => { document.getElementById('search-input').value = isActive ? '' : val; render(true); };
        } else {
            const currentVal = activeFilters[cat];
            isActive = Array.isArray(currentVal) ? currentVal.includes(val) : currentVal === val;
            label = tagLookupMap[val] || val;
            onClickAction = () => removeSingleFilter(cat, val);
        }

        const chipEl = document.createElement('div');
        chipEl.className = `chip ${isActive ? '' : 'is-off'}`;
        chipEl.innerHTML = `${label} <span class="chip-close">×</span>`;
        chipEl.onclick = onClickAction;
        container.appendChild(chipEl);
        hasActive = true;
    });

    if (hasActive) {
        const clearBtn = document.createElement('button');
        clearBtn.className = 'clear-all';
        clearBtn.textContent = 'CLEAR ALL ×';
        clearBtn.onclick = clearAllFilters;
        container.appendChild(clearBtn);
    }

    // 表示・非表示の制御だけに専念させる
    const clearFavBtn = document.getElementById('clear-fav-btn');
    if (clearFavBtn) {
        clearFavBtn.style.display = (favorites.length > 0 && showFavoritesOnly) ? 'block' : 'none';
    }
}

// 店員コメントの選定ロジック（getCommentLookup / pickStoreComments / pickKeywordComments /
// STAFF_ICON_IMAGES / MAX_STORE_COMMENTS）は comment_logic.js に分離済み（Jestでのテスト容易化のため）。
// comment_logic.js は index.html で main.js より前に読み込まれるため、ここでは呼び出すだけでよい。

/**
 * HTML 属性・本文向けにエスケープする（comments.csv 由来テキスト用）。
 * @param {string} str
 * @returns {string}
 */
function escapeHtml(str) {
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

/**
 * 結果画面上部に店員コメント＋件数コメントを表示する（PC/スマホ共通。改行は CSS の pre-line で反映）。
 * @param {number} totalMatchCount 検索にヒットした総件数
 */
function renderResultComment(totalMatchCount) {
    const container = document.getElementById('result-comment');
    if (!container) return;

    // お気に入り限定表示中は経験談は不要（文脈がすでに明確なため）
    if (showFavoritesOnly) {
        container.innerHTML = '';
        return;
    }

    if (totalMatchCount === 0) {
        container.innerHTML = '';
        return;
    }

    const searchVal = document.getElementById('search-input').value.trim();
    const storeComments = pickStoreComments(undefined, searchVal);
    // 検索ボックスの自由入力語に一致する経験談があれば、フィルター／タグ名由来のコメントは変えずに追加で1件だけ載せる
    const keywordComments = searchVal ? pickKeywordComments(searchVal).filter(c => !storeComments.includes(c)) : [];
    const allComments = storeComments.concat(keywordComments);

    let html = '';
    allComments.forEach(comment => {
        // 店員アイコン＋吹き出しで「会話」っぽく見せる（コメントごとにランダムでアイコンを選び直す）
        const staffIcon = STAFF_ICON_IMAGES[Math.floor(Math.random() * STAFF_ICON_IMAGES.length)];
        html += '<div class="store-comment-group">';
        html += `<img src="${staffIcon}" alt="店員アイコン" class="store-comment-icon" onerror="this.style.display='none'">`;
        html += '<div class="store-comment-bubbles">';
        html += `<p class="store-comment">${escapeHtml(comment)}</p>`;
        html += '</div></div>';
    });
    html += `<p class="result-count-comment">今回は<strong>${totalMatchCount}件</strong>の商品が見つかりました。</p>`;
    container.innerHTML = html;
}


function removeSingleFilter(cat, val) { // 特定のフィルターを解除

    const btn = document.querySelector(`.filter-btn[data-cat="${cat}"][data-val="${val}"]`);
    if (btn) toggleFilter(btn);
}

/**
 * ショップ検索に渡すキーワードを組み立てる。
 * 商品名先頭のブランド重複と、括弧内の説明（例: （おなかの健康を維持したい犬用））は外す。
 * @param {string} brand 商品のブランド名
 * @param {string} name 商品名
 * @returns {string}
 */
function buildShopSearchQuery(brand, name) {
    const brandName = (brand && brand !== '#') ? String(brand).trim() : '';
    let productName = (name && name !== '#') ? String(name) : '';
    productName = productName
        .replace(/（[^）]*）/g, ' ')
        .replace(/\([^)]*\)/g, ' ')
        .replace(/\s+/g, ' ')
        .trim();
    if (brandName && productName.startsWith(brandName)) return productName;
    return [brandName, productName].filter(Boolean).join(' ');
}

/**
 * モールごとの検索・アフィリエイトURLを生成する。
 * @param {'amz'|'rak'|'yah'} shop 対象ショップ
 * @param {string} brand 商品のブランド名
 * @param {string} name 商品名
 * @param {string} fallbackUrl CSVに登録済みの実商品URL（'#'なら未設定）
 * @param {string} jan JANコード（現状は未使用だが将来の拡張用に受け取っている）
 * @returns {string} 生成されたURL（未対応ショップなら'#'）
 */
function getSearchUrl(shop, brand, name, fallbackUrl, jan) { // モールごとの検索・アフィリエイトURLを生成
    // 商品名で検索することで、JANコード未対応の出品者もヒットさせる
    const q = encodeURIComponent(buildShopSearchQuery(brand, name));

    // CSVにURLがあればそれを使用、なければ検索URLを生成
    let targetShopUrl = (fallbackUrl && fallbackUrl !== '#') ? fallbackUrl : '';

    if (shop === 'amz') {
        return `https://www.amazon.co.jp/s?k=${q}&s=price-asc-rank`; // アフィリエイトIDを削除
    }
    if (shop === 'rak') {
        if (!targetShopUrl) targetShopUrl = `https://search.rakuten.co.jp/search/mall/${q}/?s=2`;
        return getMoshimoUrl('rakuten', targetShopUrl);
    }
    if (shop === 'yah') {
        if (!targetShopUrl) targetShopUrl = `https://shopping.yahoo.co.jp/search?p=${q}&ss_first=1&X=2`;
        return getMoshimoUrl('yahoo', targetShopUrl);
    }
    return '#';
}

/**
 * 商品画像の読み込みに失敗した場合、候補URLリストの次の1件を試す（画像URLのフォールバック処理）。
 * @param {HTMLImageElement} imgElement 対象のimg要素
 * @param {string} allSourcesJson 候補URLのJSON配列文字列（例: '["https://a","https://b"]'）
 * @param {string} defaultImg どの候補も失敗した場合に表示する既定画像（Data URI）
 */
function tryNextImageSource(imgElement, allSourcesJson, defaultImg) {
    let sources;
    try {
        sources = JSON.parse(allSourcesJson);
    } catch (e) {
        // JSONパース失敗時はデフォルト画像にフォールバック
        imgElement.src = defaultImg;
        return;
    }

    // ブラウザが付与した絶対パスと、JSON内の相対/絶対URLの揺れを考慮して比較
    const currentSrc = imgElement.src;
    const currentIndex = sources.findIndex(src => currentSrc.includes(src));

    if (currentIndex !== -1 && currentIndex < sources.length - 1) {
        // 次のソースを試す（無限ループ防止のため1回限り試行をマーク）
        const nextSrc = sources[currentIndex + 1];
        if (imgElement.getAttribute('data-last-tried') !== nextSrc) {
            imgElement.setAttribute('data-last-tried', nextSrc);
            imgElement.src = nextSrc;
        }
    } else {
        // これ以上試すソースがない場合、または現在のソースがリストにない場合、デフォルト画像にフォールバック
        imgElement.src = defaultImg;
    }
}

/**
 * 商品画像のURLを決定する（JANコードによる自動生成対応）。
 * @param {{ img?: string }} item 商品データ（imgは'#'・単一URL・URL配列のJSON文字列のいずれか）
 * @param {string} defaultImg imgが未設定の場合に使う既定画像（Data URI）
 * @returns {string}
 */
function getProductImageSrc(item, defaultImg) { // 商品画像のURLを決定（JANコードによる自動生成対応）
    // Python側で生成されたURLリストがある場合、最初のURLを返す
    if (item.img && item.img !== "#" && item.img.startsWith('[')) return JSON.parse(item.img)[0];
    if (item.img && item.img !== "#") return item.img; // 直接URLが指定されている場合
    return defaultImg; // いずれでもない場合
}

window.render = function(isTyping = false) { // 検索Workerへの依頼とUI更新の実行
    if (!searchWorker || !isWorkerReady) return;
    if (isTyping) visibleCount = PAGE_SIZE;
    const searchVal = document.getElementById('search-input').value;
    const searchWords = searchVal.replace(/　/g, ' ').trim().split(/\s+/).filter(w => w !== '').map(w => normalize(w));

    // チップ・お気に入りボタンの表示は軽量なので、重複防止ガードより前に常に更新する
    // （visibleChipsInResultsの変更はactiveFiltersに現れないため、ガードでスキップされると反映漏れが起きる）
    renderActiveChips();
    updateFavoriteButtonUI();

    // 現在の検索状態をキー化して、前回と全く同じなら重い処理（Worker検索・URL更新）をスキップ（重複リクエスト防止）
    const currentStateKey = JSON.stringify({searchWords, activeFilters, activeKind, visibleCount, showFavoritesOnly, favorites});
    if (currentStateKey === lastRenderStateKey) return;
    lastRenderStateKey = currentStateKey;

    searchWorker.postMessage({ searchWords, activeFilters, activeKind, visibleCount, showFavoritesOnly, favorites });
    updateURLAndGA4();
}

function handleWorkerResults(data) { // Web Workerからの検索結果を受け取って画面に表示
    if (data.type === 'PROGRESS') {
        const btn = document.getElementById('main-submit-btn');
        const percent = Math.round((data.current / data.total) * 100);
        if (btn) btn.textContent = `データを読み込み中... ${percent}%`;
        return;
    }
    if (data.type === 'READY') {
        isWorkerReady = true;
        const btn = document.getElementById('main-submit-btn');
        if (btn) btn.textContent = `全${data.total}件を表示`;
        render();
        return;
    }

    const { matchedItems, totalMatchCount, visibleCount: currentVisibleCount } = data;
    const list = document.getElementById('product-list');
    const loadMoreArea = document.getElementById('load-more-area');
    const submitBtn = document.getElementById('main-submit-btn');

    if (list) list.innerHTML = "";
    if (loadMoreArea) loadMoreArea.innerHTML = "";

    if (submitBtn) submitBtn.textContent = `${totalMatchCount}件を表示`;
    currentTotalMatchCount = totalMatchCount; // 送信用に件数を保存
    renderResultComment(totalMatchCount); // スマホ向け：店員の経験談＋件数コメントを表示

    if (totalMatchCount === 0) {
        if (list) list.innerHTML = `<div class="no-results">NO PRODUCTS FOUND<br>条件に合う商品が見つかりませんでした</div>`;
        return;
    }


    const defaultImg = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 400 380'%3E%3Crect width='400' height='380' fill='%23ffffff'/%3E%3Ctext x='50%25' y='50%25' dominant-baseline='middle' text-anchor='middle' font-family='sans-serif' font-size='20' letter-spacing='2' fill='%23bbb'%3ENO IMAGE%3C/text%3E%3C/svg%3E";

    // 商品名の「長い」判定閾値：スマホは2列グリッドでカード幅が狭くなるため、PCより低い閾値を使う
    // （描画1回につき1回だけ判定するため、件数が増えてもコストは増えない）
    const MOBILE_BREAKPOINT_PX = 768; // style.cssの @media (max-width: 768px) と合わせる
    const NAME_LONG_THRESHOLD_PC = 45;
    const NAME_LONG_THRESHOLD_MOBILE = 24;
    const nameLongThreshold = window.innerWidth <= MOBILE_BREAKPOINT_PX
        ? NAME_LONG_THRESHOLD_MOBILE
        : NAME_LONG_THRESHOLD_PC;

    matchedItems.forEach(item => {
        const card = document.createElement('div');
        card.className = 'product-card';

        const imageSrc = getProductImageSrc(item, defaultImg);

        const displayBrandName = (item.brand && item.brand !== '#') ? item.brand : '';
        let productName = item.name;
        // 商品名の先頭にブランド名が入っている場合、重複を避けるために削る
        if (displayBrandName && productName.startsWith(displayBrandName)) {
            productName = productName.replace(displayBrandName, '').trim();
        }

        const descHtml = renderCardDescHtml(item.desc);
        const tagListHtml = renderCardTagListHtml(item);

        const isFav = favorites.includes(item.id);
        const favTooltip = isFav ? 'お気に入りから削除' : 'お気に入りに追加';

        // HTML属性内（特にJavaScript呼び出し）でのクォート競合による SyntaxError を防ぐためのエスケープ処理
        // 1. JSの文字列リテラルとして成立させるためのシングルクォート/バックティック処理
        // 2. HTML属性の終了を防ぐためのダブルクォート処理 ( &quot; )
        const safeName = String(item.name || "").replace(/'/g, "\\'").replace(/"/g, '&quot;');
        const safeId = String(item.id || "").replace(/'/g, "\\'").replace(/"/g, '&quot;');
        const safeImg = String(item.img || "#").replace(/`/g, '\\`').replace(/"/g, '&quot;');
        const altName = String(item.name || "").replace(/"/g, '&quot;');
        const promoHtml = (item.promo && item.promo !== '#') ? `<span class="promo-text">${item.promo}</span>` : '';
        const brandBadgeHtml = displayBrandName ? `<span class="brand-badge">${displayBrandName}</span>` : '';

        card.innerHTML = `<div class="img-container">${(item.label && item.label !== '#') ? `<div class="featured-badge">${item.label}</div>` : ''}<img src="${imageSrc}" alt="${altName}" onload="if(this.naturalWidth <= 1) { tryNextImageSource(this, \`${safeImg}\`, defaultImg); } " onerror="tryNextImageSource(this, \`${safeImg}\`, defaultImg)" loading="lazy" decoding="async" onclick="openImageModal(this.src, '${safeName}')" style="cursor: zoom-in"></div><button class="card-fav-btn ${isFav ? 'active' : ''}" onclick="toggleFavorite('${safeId}', '${safeName}', this)" data-tooltip="${favTooltip}" aria-label="${favTooltip}">${isFav ? '❤' : '♡'}</button><div class="card-content">${brandBadgeHtml}<div class="${productName.length > nameLongThreshold ? 'product-name is-long' : 'product-name'}">${productName}</div>${descHtml}${promoHtml}${tagListHtml}<div class="shop-links">` +
            `<a href="${getSearchUrl('amz', item.brand, item.name, item.amz, item.jan)}" class="btn-shop btn-amz" target="_blank" onclick="trackEvent('Search', 'click', 'Amazon:Search')">Amazonで検索</a>` +
            `<a href="${getSearchUrl('rak', item.brand, item.name, item.rak, item.jan)}" class="btn-shop btn-rak" target="_blank" onclick="trackEvent('Search', 'click', 'Rakuten:Search')">楽天市場で検索</a>` +
            `<a href="${getSearchUrl('yah', item.brand, item.name, item.yah, item.jan)}" class="btn-shop btn-yah" target="_blank" onclick="trackEvent('Search', 'click', 'Yahoo:Search')">Yahoo!ショッピングで検索</a>` +
            `${item.a8 && item.a8 !== '#' ? `<a href="${item.a8}" class="btn-shop btn-a8" target="_blank" onclick="trackEvent('Search', 'click', 'A8:Search')">公式/他で検索</a>` : ''}` +
            `</div></div>`;
        if (list) list.appendChild(card);
    });

    let footerHtml = '';
    if (totalMatchCount > currentVisibleCount) {
        footerHtml += `<button class="btn-load-more" onclick="loadMore()">さらに表示 (${totalMatchCount - currentVisibleCount}件)</button>`;
    }
    if (loadMoreArea) loadMoreArea.innerHTML = footerHtml;
}

/**
 * 検索画面の吹き出しに、popular_searches.csv から選んだ語を入れる。
 * 語が無ければ吹き出しを隠す（スマホ用CSSの display:flex より優先するため is-empty クラスを使う）。
 */
function renderSearchHintTeaser() {
    const teaser = document.getElementById('search-hint-teaser');
    const bubble = document.getElementById('search-hint-bubble');
    if (!teaser || !bubble) return;

    const words = pickPopularSearchWords();
    const hint = formatPopularSearchHint(words);
    if (!hint) {
        bubble.textContent = '';
        teaser.classList.add('is-empty');
        return;
    }
    bubble.textContent = hint;
    teaser.classList.remove('is-empty');
}

function initializeApp() { // アプリ全体の初期化処理
    // --- iframe埋め込み対策（他サイトにまるごと埋め込まれての無断転載を防止） ---
    if (window.top !== window.self) {
        window.top.location = window.self.location;
        return;
    }

    // --- 簡易的なドメインロック（疑似サイト対策） ---
    const authorizedDomains = ['kyuni-f.github.io', 'localhost', '127.0.0.1'];
    const currentHostname = window.location.hostname;

    if (currentHostname && !authorizedDomains.includes(currentHostname)) {
        console.warn("Unauthorized domain detected. Redirecting to official site.");
        window.location.href = "https://kyuni-f.github.io/pet925/";
        return;
    }

    if (typeof tagMaster === 'undefined') return;
    tagLookupMap = getTagLookup();
    console.log("%cSTOP!", "color: red; font-size: 40px; font-weight: bold; -webkit-text-stroke: 1px black;");
    console.log("このサイトのコンテンツおよびデータの無断転載・複製を固く禁じます。");

    // --- スクロール監視：トップに戻るボタンの表示制御 ---
    const backToTopBtn = document.getElementById('floating-back-to-top');
    const clearFavBtn = document.getElementById('clear-fav-btn');

    if (backToTopBtn) {
        // クリックイベントは初期化時に一度だけ設定すればOK
        backToTopBtn.onclick = () => window.scrollTo({ top: 0, behavior: 'smooth' });
    }

    if (clearFavBtn) {
        // お気に入り一括削除のイベントもここで一度だけ設定
        clearFavBtn.onclick = clearAllFavorites;
    }

    window.addEventListener('scroll', () => {
        if (!backToTopBtn) return;
        // 結果表示モードかつ、500px以上スクロールした場合に表示
        if (window.scrollY > 500 && document.body.classList.contains('state-results')) {
            backToTopBtn.classList.add('visible');
        } else {
            backToTopBtn.classList.remove('visible');
        }
    });
    
    const version = (typeof siteVersion !== 'undefined') ? siteVersion : Date.now();
    searchWorker = new Worker('search_worker.js?v=' + version);
    searchWorker.onmessage = (e) => handleWorkerResults(e.data);
    searchWorker.onerror = (err) => {
        console.error("Worker Error:", err);
        if (document.getElementById('main-submit-btn')) document.getElementById('main-submit-btn').textContent = "エラー: データの読み込みに失敗しました";
    };
    initFilters();
    renderFilters();
    updateFavoriteButtonUI(); // 初期表示時のお気に入りボタンの状態を更新
    renderSearchHintTeaser();
}

// すでに読み込みが終わっている場合は即実行、そうでなければイベントを待つ
if (document.readyState === 'loading') {
    window.addEventListener('DOMContentLoaded', initializeApp);
} else {
    initializeApp();
}