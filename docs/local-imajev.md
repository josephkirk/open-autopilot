# Local Imajev decision model

Autopilot uses a local Imajev server at `http://127.0.0.1:18765` for typed
gameplay decisions. The separate port leaves 8765 free for Autopilot's editor
connection. Set `AUTOPILOT_IMAJEV_URL` to use another server address.

The upstream Imajev project supplies the model server and the Hugging Face
download script. On Windows with an NVIDIA GPU, from a PowerShell terminal:

```powershell
git clone https://github.com/mohit67890/imajev.git
cd imajev
git checkout 318e8dad55c12a1c6faddbec5f30489d2ee529ff
python -m venv .venv
uv pip install --python .venv\Scripts\python.exe 'torch==2.11.0+cu128' 'torchvision==0.26.0+cu128' --index https://download.pytorch.org/whl/cu128 --index-strategy unsafe-best-match
uv pip install --python .venv\Scripts\python.exe -e '.[serve,torch]'
.venv\Scripts\python scripts/download_model.py --model 4b
.venv\Scripts\python -c "from huggingface_hub import snapshot_download; snapshot_download('mohit67890/imajev-4b', revision='c9e5f132', local_dir='adapters/imajev-4b', ignore_patterns=['mlx/*'])"
```

The base checkpoint is approximately 8.7 GiB, in addition to the adapter,
Python packages and GPU memory required to load it. Start the server from the
Imajev directory and leave it running while using Autopilot:

```powershell
$env:PYTHONPATH = "src;scripts"
.venv\Scripts\python scripts/playground/server.py --backend torch --model-bundle artifacts/model-qwen4b.json --adapter adapters/imajev-4b --calibration adapters/imajev-4b/calibration.json --model-name imajev-4b --port 18765
```

The first start loads the model before the health endpoint becomes available.
`http://127.0.0.1:18765/v1/models` reports `loaded: true` once it is ready.
For upstream installation instructions on other platforms, see the
[Imajev repository](https://github.com/mohit67890/imajev).
