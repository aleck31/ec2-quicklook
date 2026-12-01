'use strict';

QuickLook.mount({
  data() {
    return {
      pickerOpen: false, activeFamily: '', typeahead: '', typeaheadAt: 0,
      multiAzTypes: JSON.parse(document.querySelector('#app').dataset.multiAzTypes || '[]'),
      volumeLimits: JSON.parse(document.querySelector('#app').dataset.volumeLimits || '{}'),
      form: { region: document.querySelector('#app').dataset.region || 'us-east-1', category: 'general', arch: '', family: '', size: '', operation: 'RunInstances', voltype: 'gp3', volsize: 60, multiAz: false, purchase: 'on-demand' },
      regions: [], operations: [], voltypes: [], categories: [], families: [], sizes: [],
      metadataLoading: false, metadataErrors: [], familyLoading: false, sizesLoading: false, sizesError: false, catalogError: false, catalogReady: false,
      pricing: false, quote: null, comparison: [], notice: '', toast: '', familyChange: '', lastEstimate: null, catalogRevision: 0, sizeRevision: 0, priceRevision: 0,
      comparisonRows: [
        { key: 'region', label: 'Region' }, { key: 'operation', label: 'OS / arch.' },
        { key: 'instance', label: 'EC2 / month' },
        { key: 'volume', label: 'EBS / month' }, { key: 'total', label: 'Total / month' },
        { key: 'cpu', label: 'vCPU / memory' }, { key: 'network', label: 'Network' },
        { key: 'effective', label: 'Price effective' }
      ]
    };
  },
  computed: {
    metadataError() { return this.metadataErrors.join(', '); },
    catalogLoading() { return this.familyLoading || this.sizesLoading; },
    categoryOptions() {
      const categories = [...this.categories];
      if (this.families.some(family => this.familyCategory(family) === 'other') && !categories.some(category => category.category === 'other')) {
        categories.push({ category: 'other', display_name: 'Other', description: '' });
      }
      return categories;
    },
    categoryFamilies() { return this.families.filter(family => this.familyCategory(family) === this.form.category); },
    selectedFamily() { return this.categoryFamilies.find(family => family.name === this.form.family); },
    familyGroups() {
      const vendors = ['AWS', 'Intel', 'AMD'];
      const names = [...new Set(this.categoryFamilies.map(family => family.vendor))];
      names.sort((a, b) => {
        const rank = vendor => vendors.includes(vendor) ? vendors.indexOf(vendor) : vendors.length;
        return rank(a) - rank(b) || a.localeCompare(b);
      });
      return names.map(vendor => ({
        name: vendor === 'AWS' ? 'AWS Graviton' : vendor || 'Other processors',
        families: this.categoryFamilies.filter(family => family.vendor === vendor).sort((a, b) => this.familyRank(a) - this.familyRank(b) || this.familyGeneration(b) - this.familyGeneration(a) || a.name.localeCompare(b.name, undefined, { numeric: true }))
      }));
    },
    multiAzAvailable() { return this.multiAzTypes.includes(this.form.voltype); },
    volumeLimit() { return this.volumeLimits[this.form.voltype] || [1, null]; },
    volumeSizeValid() {
      const [low, high] = this.volumeLimit, size = this.form.volsize;
      return Number.isInteger(size) && size >= low && (high === null || size <= high);
    },
    volumeSizeHelp() {
      const [low, high] = this.volumeLimit, range = high === null ? `at least ${low.toLocaleString()} GiB` : `${low.toLocaleString()}–${high.toLocaleString()} GiB`;
      return this.volumeSizeValid ? `${this.form.voltype}: ${range}` : `Enter a whole number, ${range} for ${this.form.voltype}.`;
    },
    canRequest() {
      return !this.pricing && this.volumeSizeValid && !this.metadataLoading && !this.metadataError && !this.catalogLoading && !this.catalogError && !this.sizesError && this.selectedFamily?.architecture === this.form.arch &&
        this.sizes.some(size => size.instanceType === this.form.size) && this.form.operation && this.form.voltype;
    },
    stale() { return this.quote && this.identity(this.quote.config) !== this.identity(this.form); },
    complete() { return this.quote && QuickLook.validPrice(this.quote.instance) && QuickLook.validPrice(this.quote.volume); },
    total() { return this.quoteTotal(this.quote); },
    // Change of the monthly total against the last successful estimate in the same currency; null when not comparable or unchanged
    priceChange() {
      const baseline = this.quote?.baseline, total = this.total;
      if (this.pricing || total === null || !baseline || baseline.value <= 0 || baseline.currency !== this.quote.instance.listPrice.pricePerUnit.currency) return null;
      const percent = (total - baseline.value) / baseline.value * 100;
      return Math.abs(percent) < 0.05 ? null : percent;
    },
    priceChangeText() {
      const size = Math.abs(this.priceChange);
      return `${size < 1 ? size.toFixed(1) : Math.round(size)}%`;
    },
    estimateState() {
      if (this.pricing || !this.quote) return 'neutral';
      if (this.quote.instanceError || this.quote.volumeError || this.total === null) return 'error';
      return this.priceChange === null ? 'neutral' : this.priceChange > 0 ? 'up' : 'down';
    },
    inComparison() { return Boolean(this.quote) && this.comparison.some(item => this.identity(item.config) === this.identity(this.quote.config)); },
    canAdd() { return this.complete && this.total !== null && !this.stale && !this.pricing && !this.inComparison && this.comparison.length < 8; }
  },
  watch: {
    'form.voltype'() { if (!this.multiAzAvailable) this.form.multiAz = false; },
    form: { deep: true, handler() {
      if (this.pricing) { this.cancelPrice(false); this.notice = 'Configuration changed. Get price to update the estimate.'; }
      this.saveSession();
    } },
    quote: { deep: true, handler() { this.saveSession(); } },
    comparison: { deep: true, handler() { this.saveSession(); } }
  },
  async mounted() {
    this.catalogController = null;
    this.sizeController = null;
    this.priceController = null;
    const saved = QuickLook.readSession();
    if (saved?.form && this.validConfig(saved.form)) this.form = { ...this.form, ...saved.form };
    const requestedRegion = new URLSearchParams(location.search).get('region');
    if (requestedRegion) this.form.region = requestedRegion;
    if (saved?.quote && this.validQuote(saved.quote)) { this.quote = saved.quote; this.rememberEstimate(saved.quote); }
    if (Array.isArray(saved?.comparison)) this.comparison = saved.comparison.filter(item => this.validQuote(item) && this.quoteTotal(item) !== null).slice(0, 8);
    document.querySelector('#startup-status')?.remove();
    await this.loadMetadata();
  },
  methods: {
    money: QuickLook.money,
    validConfig(value) {
      return value && ['region', 'arch', 'family', 'size', 'operation', 'voltype'].every(key => typeof value[key] === 'string') && Number.isInteger(value.volsize) && value.volsize > 0;
    },
    validQuote(value) { return value && this.validConfig(value.config) && (QuickLook.validPrice(value.instance) || QuickLook.validPrice(value.volume)); },
    identity(config) { return JSON.stringify(['region', 'arch', 'family', 'size', 'operation', 'voltype', 'volsize'].map(key => config[key]).concat(Boolean(config.multiAz))); },
    purchaseLabel(config) { return config.purchase === 'spot' ? 'Spot' : 'On-demand'; },
    volumeLabel(config) { return config.multiAz ? `${config.voltype} Multi-AZ` : config.voltype; },
    productMoney(product) { return QuickLook.validPrice(product) ? this.money(product.listPrice.pricePerUnit) : 'Unavailable'; },
    quoteTotal(quote) {
      if (!QuickLook.validPrice(quote?.instance) || !QuickLook.validPrice(quote?.volume)) return null;
      const instance = quote.instance.listPrice.pricePerUnit, volume = quote.volume.listPrice.pricePerUnit;
      return instance.currency === volume.currency ? instance.value + volume.value : null;
    },
    effectiveLine(quote) {
      const parts = [];
      if (quote.instance) parts.push(`EC2 price effective ${this.effectiveDate(quote.instance)}`);
      if (quote.volume) parts.push(`EBS price effective ${this.effectiveDate(quote.volume)}`);
      return parts.join(' · ');
    },
    effectiveDate(product) { return product?.listPrice?.effectiveDate?.slice(0, 10) || 'Unavailable'; },
    regionLabel(code) { const region = this.regions.find(region => region.code === code); return region?.name ? `${code} — ${region.name}` : code; },
    operationLabel(code) { return this.operations.find(operation => operation.operation === code)?.platform || code; },
    async loadMetadata() {
      if (this.metadataLoading) return;
      this.metadataLoading = true;
      const lists = [ ['regions', 'regions'], ['operations', 'operating systems'], ['voltypes', 'EBS volume types'], ['categories', 'instance categories'] ];
      const pending = lists.filter(([key]) => !this[key].length);
      const results = await Promise.allSettled(pending.map(([key]) => QuickLook.request(`instance/${key}`)));
      this.metadataErrors = [];
      results.forEach((result, index) => {
        const [key, label] = pending[index];
        if (result.status === 'fulfilled' && Array.isArray(result.value) && result.value.length) this[key] = result.value;
        else this.metadataErrors.push(label);
      });
      this.metadataLoading = false;
      if (this.metadataErrors.length) return;
      if (!this.regions.some(region => region.code === this.form.region)) this.form.region = this.regions[0].code;
      if (!this.operations.some(operation => operation.operation === this.form.operation)) this.form.operation = this.operations[0].operation;
      if (!this.voltypes.includes(this.form.voltype)) this.form.voltype = this.voltypes[0];
      await this.loadFamilies(true);
    },
    familyCategory(family) { return this.categories.some(category => category.category === family.category) ? family.category : 'other'; },
    categoryLabel(category) { return category.description ? `${category.display_name} — ${category.description}` : category.display_name; },
    familyRank(family) { return family.retired ? 1 : 0; },
    // Generation is the number after the series letters: m9gd -> 9, u7in-16tb -> 7, u-6tb1 -> 0
    familyGeneration(family) { return Number(family.name.match(/^[a-z]+(\d+)/)?.[1] || 0); },
    familyClass(family) { return family ? { rec: family.currentGeneration && !family.retired, legacy: family.retired } : {}; },
    familyStatus(family) { return !family ? '' : family.retired ? ', legacy' : family.currentGeneration ? ', recommended' : ''; },
    // The vendor is already the group heading; keep only what the note adds (storage, GPU, Graviton generation)
    familyNote(family) { return (family.note || '').split('/').map(part => part.trim()).filter(part => part && !['Intel', 'AMD', 'ARM', 'Graviton'].includes(part)).join(' · '); },
    optionId(name) { return `family-option-${name}`; },
    pickerFamilies() { return this.familyGroups.flatMap(group => group.families); },
    togglePicker() { this.pickerOpen ? this.closePicker() : this.openPicker(); },
    openPicker() {
      if (!this.categoryFamilies.length) return;
      this.pickerOpen = true;
      const name = this.form.family || this.pickerFamilies()[0]?.name;
      this.activeFamily = name;
      // Center the current choice so its neighbours (and group heading) stay visible
      this.$nextTick(() => {
        const list = this.$refs.pickerList, option = document.getElementById(this.optionId(name));
        if (list && option) list.scrollTop = option.offsetTop - (list.clientHeight - option.offsetHeight) / 2;
      });
    },
    closePicker() { this.pickerOpen = false; },
    moveActive(name) {
      if (!name) return;
      this.activeFamily = name;
      this.$nextTick(() => document.getElementById(this.optionId(name))?.scrollIntoView({ block: 'nearest' }));
    },
    chooseFamily(name) {
      this.closePicker();
      if (name && name !== this.form.family) { this.form.family = name; this.familyChange = ''; this.loadSizes(); }
    },
    pickerKey(event) {
      const names = this.pickerFamilies().map(family => family.name);
      const index = names.indexOf(this.activeFamily);
      const move = target => { event.preventDefault(); if (!this.pickerOpen) this.openPicker(); else this.moveActive(names[Math.max(0, Math.min(names.length - 1, target))]); };
      switch (event.key) {
        case 'ArrowDown': return move(index + 1);
        case 'ArrowUp': return move(index - 1);
        case 'Home': return this.pickerOpen && move(0);
        case 'End': return this.pickerOpen && move(names.length - 1);
        case 'PageDown': return this.pickerOpen && move(index + 8);
        case 'PageUp': return this.pickerOpen && move(index - 8);
        case 'Enter': case ' ':
          event.preventDefault();
          return this.pickerOpen ? this.chooseFamily(this.activeFamily) : this.openPicker();
        case 'Escape': if (this.pickerOpen) { event.preventDefault(); this.closePicker(); } return;
        case 'Tab': return this.closePicker();
      }
      if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
        const now = Date.now();
        this.typeahead = (now - this.typeaheadAt < 700 ? this.typeahead : '') + event.key.toLowerCase();
        this.typeaheadAt = now;
        const match = names.find(name => name.startsWith(this.typeahead));
        if (match) { if (!this.pickerOpen) this.openPicker(); this.moveActive(match); }
      }
    },
    defaultFamily() {
      const current = this.categoryFamilies.filter(family => family.currentGeneration);
      const choices = current.length ? current : this.categoryFamilies;
      return choices.find(family => family.name === 'm7i') || choices.find(family => family.vendor === 'Intel') || choices[0];
    },
    async loadFamilies(preserve = false) {
      this.catalogController?.abort();
      this.sizeController?.abort();
      this.sizeRevision++;
      this.sizesLoading = false;
      this.sizesError = false;
      const controller = new AbortController();
      this.catalogController = controller;
      const revision = ++this.catalogRevision;
      const preferredFamily = this.form.family, preferredSize = this.form.size;
      this.familyChange = '';
      const region = this.form.region;
      this.form.family = '';
      this.form.arch = '';
      this.form.size = '';
      this.families = [];
      this.sizes = [];
      this.familyLoading = true;
      this.catalogError = false;
      this.catalogReady = false;
      try {
        const families = await QuickLook.request('instance/family', { region }, controller.signal);
        if (revision !== this.catalogRevision) return;
        if (!Array.isArray(families)) throw new Error('Invalid instance families');
        this.families = families;
        const restored = preserve === true && families.find(family => family.name === preferredFamily);
        if (restored) this.form.category = this.familyCategory(restored);
        else if (!this.categoryOptions.some(category => category.category === this.form.category)) this.form.category = this.categoryOptions.find(category => category.category === 'general')?.category || this.categoryOptions[0]?.category || '';
        const family = this.categoryFamilies.find(family => family.name === preferredFamily) || this.defaultFamily();
        this.form.family = family?.name || '';
        this.catalogReady = true;
        await this.loadSizes(preserve === true ? preferredSize : '');
        if (revision === this.catalogRevision && preferredFamily && this.form.family !== preferredFamily) {
          this.familyChange = this.form.family ? `${preferredFamily} isn't offered here, so ${this.form.family} is selected.` : `${preferredFamily} isn't offered here. Choose another category or region.`;
          this.notice = this.familyChange;
        }
      } catch (error) {
        if (revision === this.catalogRevision && error.name !== 'AbortError') this.catalogError = true;
      } finally {
        if (revision === this.catalogRevision) this.familyLoading = false;
      }
    },
    changeCategory() {
      this.form.family = this.defaultFamily()?.name || '';
      this.loadSizes();
    },
    async loadSizes(preferred = '') {
      this.sizeController?.abort();
      const revision = ++this.sizeRevision;
      const controller = new AbortController();
      this.sizeController = controller;
      const family = this.selectedFamily;
      this.form.arch = family?.architecture || '';
      this.form.size = '';
      this.sizes = [];
      this.sizesError = false;
      this.sizesLoading = false;
      if (!family) return;
      this.sizesLoading = true;
      try {
        const sizes = await QuickLook.request('instance/sizes', { region: this.form.region, arch: family.architecture, family: family.name }, controller.signal);
        if (revision !== this.sizeRevision) return;
        if (!Array.isArray(sizes)) throw new Error('Invalid sizes');
        this.sizes = sizes.filter(size => size.instanceFamily === family.name).sort((a, b) => this.sizeRank(a.instanceType) - this.sizeRank(b.instanceType) || a.instanceType.localeCompare(b.instanceType, undefined, { numeric: true }));
        this.selectSizes(preferred);
      } catch (error) {
        if (revision === this.sizeRevision && error.name !== 'AbortError') this.sizesError = true;
      } finally {
        if (revision === this.sizeRevision) this.sizesLoading = false;
      }
    },
    sizeRank(type) {
      const suffix = type.split('.')[1];
      const ranks = { nano: 0, micro: 1, small: 2, medium: 3, large: 4, xlarge: 5 };
      const multiple = /^(\d+)xlarge$/.exec(suffix);
      return ranks[suffix] ?? (multiple ? 5 + Number(multiple[1]) : Number.MAX_SAFE_INTEGER);
    },
    selectSizes(preferred = '') {
      const choices = this.sizes;
      this.form.size = (typeof preferred === 'string' && this.sizes.find(size => size.instanceType === preferred)?.instanceType) || choices.find(size => size.instanceType.endsWith('.large'))?.instanceType || choices[0]?.instanceType || '';
    },
    cancelPrice(announce) {
      this.priceController?.abort();
      this.priceRevision++;
      this.pricing = false;
      if (announce) this.notice = 'Price request cancelled.';
    },
    priceError(error, component, config) {
      if (component === 'EBS' && error.code === 'NOT_FOUND' && config?.multiAz) return `Multi-AZ ${config.voltype} isn't offered in ${config.region}. Clear Multi-AZ or choose another region.`;
      return error.code === 'NOT_FOUND' || error.status === 404
        ? `No ${component} price returned for this configuration. Choose another ${component === 'EC2' ? 'operating system, instance size or region' : 'volume type or region'}.`
        : `Could not get the ${component} price. Your configuration is kept. Please retry.`;
    },
    async fetchComponent(component, config, signal) {
      const params = component === 'instance'
        ? { region: config.region, typesize: config.size, op: config.operation }
        : { region: config.region, type: config.voltype, size: config.volsize, ...(config.multiAz ? { az: 'multi-az-1' } : {}) };
      const product = await QuickLook.request(`product/${component}`, params, signal);
      if (!QuickLook.validPrice(product)) {
        const error = new Error('No price'); error.code = 'NOT_FOUND'; throw error;
      }
      return product;
    },
    revealEstimate() {
      this.$nextTick(() => {
        if (window.matchMedia('(max-width: 991px)').matches) document.querySelector('#estimate').scrollIntoView({ block: 'start' });
      });
    },
    async getPrice() {
      if (!this.$refs.form.reportValidity()) return;
      if (!this.canRequest) { this.notice = 'Choose valid instance and EBS options before getting a price.'; return; }
      this.cancelPrice(false);
      const revision = this.priceRevision;
      const controller = new AbortController(); this.priceController = controller;
      const config = { ...this.form };
      const baseline = this.lastEstimate;
      this.quote = null;
      this.pricing = true;
      this.notice = 'Getting EC2 and EBS prices.';
      this.revealEstimate();
      const results = await Promise.allSettled(['instance', 'volume'].map(component => this.fetchComponent(component, config, controller.signal)));
      if (revision !== this.priceRevision) return;
      const quote = { config, baseline, fetchedAt: new Date().toISOString(), instance: null, volume: null, instanceError: '', volumeError: '' };
      results.forEach((result, index) => {
        const component = index === 0 ? 'instance' : 'volume';
        if (result.status === 'fulfilled') quote[component] = result.value;
        else quote[`${component}Error`] = this.priceError(result.reason, index === 0 ? 'EC2' : 'EBS', config);
      });
      this.quote = quote;
      this.rememberEstimate(quote);
      this.pricing = false;
      this.notice = this.complete ? 'Prices loaded.' : 'Price request finished with an error. Retry the unavailable price.';
      this.revealEstimate();
    },
    async retryComponent(component) {
      if (!this.quote || this.stale || this.pricing) return;
      this.cancelPrice(false);
      const revision = this.priceRevision;
      const controller = new AbortController(); this.priceController = controller;
      const quote = this.quote;
      this.pricing = true;
      this.notice = `Retrying ${component === 'instance' ? 'EC2' : 'EBS'} price.`;
      try {
        const product = await this.fetchComponent(component, quote.config, controller.signal);
        if (revision !== this.priceRevision) return;
        quote[component] = product;
        quote[`${component}Error`] = '';
        quote.fetchedAt = new Date().toISOString();
        this.rememberEstimate(quote);
        this.notice = 'Price loaded.';
      } catch (error) {
        if (revision === this.priceRevision) { quote[`${component}Error`] = this.priceError(error, component === 'instance' ? 'EC2' : 'EBS', quote.config); this.notice = 'Price is still unavailable.'; }
      } finally { if (revision === this.priceRevision) this.pricing = false; }
    },
    addComparison() {
      if (!this.canAdd) return;
      this.comparison.push(JSON.parse(JSON.stringify(this.quote)));
      this.notice = 'Added to comparison.';
    },
    removeComparison(index) {
      this.comparison.splice(index, 1);
      this.notice = 'Configuration removed.';
      this.$nextTick(() => this.$refs.comparisonTitle.focus({ preventScroll: true }));
    },
    clearComparison() { this.comparison = []; this.notice = 'Comparison cleared.'; this.$nextTick(() => this.$refs.comparisonTitle.focus()); },
    comparisonValue(item, key) {
      switch (key) {
        case 'region': return this.regionLabel(item.config.region);
        case 'operation': return `${this.operationLabel(item.config.operation)} / ${item.config.arch}`;
        case 'instance': return this.productMoney(item.instance);
        case 'volume': return `${this.volumeLabel(item.config)} · ${item.config.volsize} GiB · ${this.productMoney(item.volume)}`;
        case 'total': return this.money({ currency: item.instance.listPrice.pricePerUnit.currency, value: this.quoteTotal(item) });
        case 'cpu': return `${item.instance.hardwareSpecs.vcpu} / ${item.instance.hardwareSpecs.memory}`;
        case 'network': return item.instance.hardwareSpecs.networkPerformance;
        case 'effective': return `EC2 ${this.effectiveDate(item.instance)} / EBS ${this.effectiveDate(item.volume)}`;
      }
    },
    detailUrl(config) { return `detail?${new URLSearchParams({ region: config.region, type: config.size })}`; },
    openDetail(event) {
      if (this.saveSession()) return;
      event.preventDefault();
      window.open(event.currentTarget.href, '_blank', 'noopener');
      this.showToast('Specifications opened in a new tab. Keep this tab open to keep your comparison.');
    },
    rememberEstimate(quote) {
      const value = this.quoteTotal(quote);
      if (value !== null) this.lastEstimate = { currency: quote.instance.listPrice.pricePerUnit.currency, value };
    },
    showToast(message) {
      this.toast = message;
      this.notice = message;
      this.resumeToast();
    },
    pauseToast() { clearTimeout(this.toastTimer); },
    resumeToast() { clearTimeout(this.toastTimer); this.toastTimer = setTimeout(() => { this.toast = ''; }, 5000); },
    closeToast() { clearTimeout(this.toastTimer); this.toast = ''; },
    saveSession() {
      const saved = QuickLook.writeSession({ form: { ...this.form }, quote: this.quote, comparison: this.comparison });
      if (!saved && !this.storageWarned) { this.storageWarned = true; this.showToast('This browser can’t save your worksheet. Keep this tab open to keep your comparison.'); }
      return saved;
    }
  }
});
