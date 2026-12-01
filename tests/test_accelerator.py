from chalicelib import catalog


def test_gpu_summary_counts_devices():
    detail = {'GpuInfo': {'Gpus': [{'Name': 'H100', 'Manufacturer': 'NVIDIA', 'Count': 8, 'GpuPartitionSize': 1.0}]}}
    assert catalog.accelerator_summary(detail) == {'kind': 'GPU', 'summary': '8 × NVIDIA H100'}


def test_fractional_gpu_and_neuron_device():
    gpu = {'GpuInfo': {'Gpus': [{'Name': 'L4', 'Manufacturer': 'NVIDIA', 'Count': 0, 'GpuPartitionSize': 0.125}]}}
    assert catalog.accelerator_summary(gpu)['summary'] == '1/8 × NVIDIA L4'
    neuron = {'NeuronInfo': {'NeuronDevices': [{'Name': 'Trainium2', 'Count': 16}]}}
    assert catalog.accelerator_summary(neuron) == {'kind': 'Accelerator', 'summary': '16 × AWS Trainium2'}


def test_no_accelerator():
    assert catalog.accelerator_summary({'ProcessorInfo': {}}) is None
