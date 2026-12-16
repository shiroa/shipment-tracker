"""后台查询线程:避免查询时阻塞 UI。支持单源 QueryRunner 与多源 RouterRunner。"""
from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from ..models import TrackRecord


class QueryWorker(QThread):
    """在子线程执行 runner(QueryRunner / RouterRunner),通过信号回报进度与结果。"""

    progress = Signal(int, int, str)          # (当前第几票, 总数, 说明)
    record_done = Signal(object)              # 每票完成(TrackRecord)
    batch_done = Signal(list)                 # list[TrackRecord]
    batch_error = Signal(str)

    def __init__(self, runner, ids: list[str], parent=None, force_refresh: bool = False):
        super().__init__(parent)
        self._runner = runner                 # 鸭子类型:run(ids, progress, on_record) / request_stop()
        self._ids = list(ids)
        self._force_refresh = force_refresh

    def request_stop(self) -> None:
        try:
            self._runner.request_stop()
        except Exception:  # noqa: BLE001 - 停止请求失败不应冒到 UI 槽里
            pass

    def run(self) -> None:
        try:
            results = self._runner.run(
                self._ids,
                progress=self._on_progress,
                on_record=self.record_done.emit,
                force_refresh=self._force_refresh,
            )
            self.batch_done.emit(results)
        except Exception as e:  # noqa: BLE001
            self.batch_error.emit(str(e))

    def _on_progress(self, done: int, total: int, text: str) -> None:
        self.progress.emit(done, total, text)
