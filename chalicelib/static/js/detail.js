'use strict';

QuickLook.mount({
  data() {
    const element = document.querySelector('#app');
    return { region: element.dataset.region, type: element.dataset.type, detail: null, loading: true, error: false, notFound: false, notice: '', revision: 0 };
  },
  computed: {
    visibleDetail() { const { CurrentGeneration, ...detail } = this.detail || {}; return detail; },
    groups() {
      const d = this.detail;
      if (!d) return [];
      const ebs = d.EbsInfo?.EbsOptimizedInfo;
      const groups = [
        { title: 'Compute', rows: [
          ['Architecture', d.ProcessorInfo?.SupportedArchitectures], ['vCPUs', d.VCpuInfo?.DefaultVCpus],
          ['Cores', d.VCpuInfo?.DefaultCores], ['Threads per core', d.VCpuInfo?.DefaultThreadsPerCore],
          ['Memory', d.MemoryInfo?.SizeInMiB != null ? `${d.MemoryInfo.SizeInMiB / 1024} GiB` : null],
          ['Clock', this.unit(d.ProcessorInfo?.SustainedClockSpeedInGhz, 'GHz')], ['Manufacturer', d.ProcessorInfo?.Manufacturer],
          ['Hypervisor', d.BareMetal ? 'Bare metal' : d.Hypervisor], ['Valid core counts', d.VCpuInfo?.ValidCores], ['Valid threads per core', d.VCpuInfo?.ValidThreadsPerCore]
        ] },
        { title: 'Network', rows: [
          ['Performance', d.NetworkInfo?.NetworkPerformance], ['Maximum interfaces', d.NetworkInfo?.MaximumNetworkInterfaces],
          ['IPv4 addresses per interface', d.NetworkInfo?.Ipv4AddressesPerInterface], ['IPv6 addresses per interface', d.NetworkInfo?.Ipv6AddressesPerInterface],
          ['IPv6', d.NetworkInfo?.Ipv6Supported], ['ENA', d.NetworkInfo?.EnaSupport], ['EFA', d.NetworkInfo?.EfaSupported],
          ['Encryption in transit', d.NetworkInfo?.EncryptionInTransitSupported]
        ] },
        { title: 'Storage', rows: [
          ['Instance storage', d.InstanceStorageSupported ? 'Supported' : 'EBS only'], ['Local capacity', this.unit(d.InstanceStorageInfo?.TotalSizeInGB, 'GB')],
          ['EBS optimized', d.EbsInfo?.EbsOptimizedSupport], ['Baseline EBS bandwidth', this.unit(ebs?.BaselineBandwidthInMbps, 'Mbps')],
          ['Maximum EBS bandwidth', this.unit(ebs?.MaximumBandwidthInMbps, 'Mbps')], ['Baseline EBS IOPS', ebs?.BaselineIops],
          ['Maximum EBS IOPS', ebs?.MaximumIops], ['NVMe', d.EbsInfo?.NvmeSupport], ['Encryption', d.EbsInfo?.EncryptionSupport]
        ] },
        { title: 'Capabilities', rows: [
          ['Boot modes', d.SupportedBootModes], ['Usage classes', d.SupportedUsageClasses], ['Hibernation', d.HibernationSupported],
          ['Dedicated hosts', d.DedicatedHostsSupported], ['Auto recovery', d.AutoRecoverySupported], ['Nitro TPM', d.NitroTpmSupport], ['Nitro Enclaves', d.NitroEnclavesSupport]
        ] }
      ];
      if (d.GpuInfo) groups.push({ title: 'GPU', rows: [['Devices', d.GpuInfo.Gpus?.map(gpu => `${gpu.Count} × ${gpu.Manufacturer} ${gpu.Name}`)], ['Total GPU memory', this.unit(d.GpuInfo.TotalGpuMemoryInMiB / 1024, 'GiB')]] });
      if (d.InferenceAcceleratorInfo) groups.push({ title: 'Inference accelerators', rows: [['Devices', d.InferenceAcceleratorInfo.Accelerators?.map(accelerator => `${accelerator.Count} × ${accelerator.Manufacturer} ${accelerator.Name}`)]] });
      return groups.map(group => ({ ...group, rows: group.rows.filter(row => row[1] !== null && row[1] !== undefined) }));
    }
  },
  mounted() { document.querySelector('#startup-status')?.remove(); this.loadDetail(); },
  methods: {
    unit(value, unit) { return value == null ? null : `${value} ${unit}`; },
    display(value) { return typeof value === 'boolean' ? (value ? 'Supported' : 'Unsupported') : Array.isArray(value) ? value.join(', ') : value; },
    async loadDetail() {
      this.controller?.abort();
      this.controller = new AbortController();
      const revision = ++this.revision;
      this.loading = true; this.error = false; this.notFound = false;
      this.notice = 'Loading specifications.';
      try {
        const detail = await QuickLook.request('instance/detail', { region: this.region, type: this.type }, this.controller.signal);
        if (!detail?.InstanceType) throw new Error('Invalid specifications');
        if (revision === this.revision) { this.detail = detail; this.notice = 'Specifications loaded.'; }
      } catch (error) {
        if (revision !== this.revision || error.name === 'AbortError') return;
        this.error = true;
        this.notFound = error.code === 'NOT_FOUND' || error.status === 404;
        this.notice = this.notFound ? 'Specifications not found.' : 'Could not load specifications.';
      } finally { if (revision === this.revision) this.loading = false; }
    }
  }
});
