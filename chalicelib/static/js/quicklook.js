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
    app.config.compilerOptions.delimiters = ['[[', ']]'];
    return app.mount('#app');
  }
};
