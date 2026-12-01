'use strict';

window.QuickLook = {
  storageKey: `ec2-quicklook:worksheet:v1:${new URL('.', location.href).pathname}`,
  money(price) {
    return price && Number.isFinite(Number(price.value))
      ? `${price.currency} ${Number(price.value).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
      : 'Unavailable';
  },
  validPrice(product) {
    const price = product?.listPrice?.pricePerUnit;
    return price && typeof price.currency === 'string' && typeof price.value === 'number' && Number.isFinite(price.value) && price.value >= 0;
  },
  async request(path, params = {}, signal) {
    const controller = new AbortController();
    const abort = () => controller.abort();
    if (signal?.aborted) controller.abort();
    signal?.addEventListener('abort', abort, { once: true });
    let timedOut = false;
    const timeout = setTimeout(() => { timedOut = true; controller.abort(); }, 26000);
    try {
      const query = new URLSearchParams(params).toString();
      const response = await fetch(path + (query ? `?${query}` : ''), { signal: controller.signal });
      const data = await response.json();
      if (!response.ok || data?.error) {
        const error = new Error('Request failed');
        error.code = data?.code;
        error.status = response.status;
        throw error;
      }
      return data;
    } catch (error) {
      if (timedOut) throw new Error('Request timed out');
      throw error;
    } finally {
      clearTimeout(timeout);
      signal?.removeEventListener('abort', abort);
    }
  },
  readSession() {
    try { return JSON.parse(sessionStorage.getItem(this.storageKey)); }
    catch { return null; }
  },
  writeSession(value) {
    try { sessionStorage.setItem(this.storageKey, JSON.stringify(value)); return true; }
    catch { return false; }
  },
  mount(options) {
    const app = Vue.createApp(options);
    app.component('list-picker', QuickLook.ListPicker);
    app.config.compilerOptions.delimiters = ['[[', ']]'];
    return app.mount('#app');
  }
};

// Listbox with per-option marks and notes, used where a native <select> can't style its options.
// options: [{ value, label, note, cls: { rec, legacy }, status, group }]
QuickLook.ListPicker = {
  props: { id: String, labelledby: String, describedby: String, modelValue: String, options: Array, disabled: Boolean, placeholder: { type: String, default: 'Choose…' } },
  emits: ['update:modelValue', 'change'],
  data() { return { open: false, active: '', typeahead: '', typeaheadAt: 0 }; },
  computed: {
    selected() { return this.options.find(option => option.value === this.modelValue); },
    groups() {
      const groups = [];
      for (const option of this.options) {
        const last = groups[groups.length - 1];
        if (last && last.name === (option.group || '')) last.options.push(option);
        else groups.push({ name: option.group || '', options: [option] });
      }
      return groups;
    }
  },
  methods: {
    optionId(value) { return `${this.id}-option-${value}`; },
    toggle() { this.open ? this.close() : this.show(); },
    show() {
      if (!this.options.length) return;
      this.open = true;
      this.active = this.modelValue || this.options[0].value;
      // Center the current choice so its neighbours (and group heading) stay visible
      this.$nextTick(() => {
        const list = this.$refs.list, option = document.getElementById(this.optionId(this.active));
        if (list && option) list.scrollTop = option.offsetTop - (list.clientHeight - option.offsetHeight) / 2;
      });
    },
    close() { this.open = false; },
    moveTo(value) {
      if (!value) return;
      this.active = value;
      this.$nextTick(() => document.getElementById(this.optionId(value))?.scrollIntoView({ block: 'nearest' }));
    },
    choose(value) {
      this.close();
      if (value && value !== this.modelValue) { this.$emit('update:modelValue', value); this.$emit('change', value); }
    },
    key(event) {
      const values = this.options.map(option => option.value);
      const index = values.indexOf(this.active);
      const move = target => { event.preventDefault(); if (!this.open) this.show(); else this.moveTo(values[Math.max(0, Math.min(values.length - 1, target))]); };
      switch (event.key) {
        case 'ArrowDown': return move(index + 1);
        case 'ArrowUp': return move(index - 1);
        case 'Home': return this.open && move(0);
        case 'End': return this.open && move(values.length - 1);
        case 'PageDown': return this.open && move(index + 8);
        case 'PageUp': return this.open && move(index - 8);
        case 'Enter': case ' ':
          event.preventDefault();
          return this.open ? this.choose(this.active) : this.show();
        case 'Escape': if (this.open) { event.preventDefault(); this.close(); } return;
        case 'Tab': return this.close();
      }
      if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
        const now = Date.now();
        this.typeahead = (now - this.typeaheadAt < 700 ? this.typeahead : '') + event.key.toLowerCase();
        this.typeaheadAt = now;
        const match = values.find(value => value.startsWith(this.typeahead));
        if (match) { if (!this.open) this.show(); this.moveTo(match); }
      }
    }
  },
  template: `<div class="picker">
    <button :id="id" type="button" role="combobox" class="picker-button" aria-haspopup="listbox" :aria-controls="id + '-list'" :aria-expanded="String(open)" :aria-activedescendant="open && active ? optionId(active) : null" :aria-labelledby="labelledby + ' ' + id + '-value'" :aria-describedby="describedby" :disabled="disabled || !options.length" @click="toggle" @keydown="key" @blur="close">
      <span :id="id + '-value'" class="picker-value" :class="selected && selected.cls"><span v-if="selected" class="mark" aria-hidden="true"></span>[[ selected ? selected.label : placeholder ]]<span class="visually-hidden">[[ selected && selected.status ]]</span></span>
    </button>
    <ul v-show="open" :id="id + '-list'" ref="list" class="picker-list" role="listbox" :aria-labelledby="labelledby" @mousedown.prevent>
      <template v-for="group in groups" :key="group.name">
        <li v-if="group.name" role="presentation" class="picker-group">[[ group.name ]]</li>
        <li v-for="option in group.options" :key="option.value" :id="optionId(option.value)" role="option" :aria-selected="String(option.value === modelValue)" :class="[option.cls, { active: option.value === active }]" @mousedown.prevent="choose(option.value)" @mousemove="active = option.value"><span class="mark" aria-hidden="true"></span>[[ option.label ]]<span v-if="option.note" class="note">[[ option.note ]]</span><span class="visually-hidden">[[ option.status ]]</span></li>
      </template>
    </ul>
  </div>`
};
