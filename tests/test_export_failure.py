from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from smneg import window, window_export      # the export code lives in window_export
from smneg.export import ExportMetadata
from smneg.models import FrameItem


@pytest.mark.parametrize('missing', [{0}, {1}, {0, 1}])
def test_missing_full_source_never_exports_preview(tmp_path, monkeypatch, missing):
    items = [FrameItem(i, str(tmp_path / f'{i}.nef'), np.ones((2, 2, 3))) for i in range(2)]
    options = MagicMock()
    options.exec.return_value = True
    options.info.return_value = {}
    options.selected_indices.return_value = [0, 1]
    options.metadata.return_value = ExportMetadata(*([''] * 11))
    options.file_format.currentData.return_value = 'jpeg'
    options.output_names.return_value = ['0.jpg', '1.jpg']
    options.destination.text.return_value = str(tmp_path)
    options.quality.value.return_value = 95
    options.max_edge.value.return_value = 0
    options.sequence_parameters.return_value = (1, 3)
    options.embed.isChecked.return_value = False
    options.sidecar.isChecked.return_value = False
    monkeypatch.setattr(window_export, 'ExportDialog', lambda *args: options)
    progress = MagicMock()
    progress.wasCanceled.return_value = False
    monkeypatch.setattr(window_export, 'QProgressDialog', lambda *args: progress)
    box = MagicMock()
    box.clickedButton.return_value = None
    messages = MagicMock(return_value=box)
    monkeypatch.setattr(window_export, 'QMessageBox', messages)
    saves = []
    monkeypatch.setattr(window_export, 'save_image', lambda path, *args, **kwargs: saves.append(path.name) or (2, 2))
    app = SimpleNamespace(items=items, current_idx=0, session_info={}, persist_project=lambda: True,
        load_scan=lambda path, **kwargs: None if int(Path(path).stem) in missing else np.ones((2, 2, 3)),
        load_error=lambda path: 'unreadable file',
        render_frame=MagicMock(return_value=np.zeros((2, 2, 3), dtype=np.uint8)))
    window.SMnegWindow.export_batch(app)
    assert saves == [f'{i}.jpg' for i in range(2) if i not in missing]
    assert app.render_frame.call_count == 2 - len(missing)
    assert 'not exported' in box.setText.call_args.args[0]


def test_export_this_frame_opens_the_export_with_that_frame_alone(tmp_path, monkeypatch):
    items = [FrameItem(i, str(tmp_path / f'{i}.nef'), np.ones((2, 2, 3))) for i in range(3)]
    options = MagicMock()
    options.exec.return_value = False                  # the dialog is closed: only what it was opened with matters
    opened = []
    monkeypatch.setattr(window_export, 'ExportDialog', lambda *args: opened.append(args) or options)
    messages = MagicMock()
    monkeypatch.setattr(window_export, 'QMessageBox', messages)
    app = SimpleNamespace(items=items, current_idx=1, session_info={})
    app.export_batch = lambda **kwargs: window.SMnegWindow.export_batch(app, **kwargs)
    window.SMnegWindow.export_frame(app)
    assert opened[0][3] == 1                           # the selected frame, by its index
    options.select_current.assert_called_once()
    # the whole export leaves the dialog's own ticks alone
    window.SMnegWindow.export_batch(app, False)        # as a button's click calls it
    options.select_current.assert_called_once()
    # a passed frame is left out of every export: said, and no dialog
    items[1].is_passed = True
    window.SMnegWindow.export_frame(app)
    assert len(opened) == 2 and messages.warning.called
