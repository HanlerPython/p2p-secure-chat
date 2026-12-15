import sys

from PySide6.QtWidgets import QApplication

from core.chat_worker import ChatWorker
from ui.main_window import MainWindow
from ui.theme import apply_theme


def main() -> int:
    app = QApplication(sys.argv)
    apply_theme("light")

    worker = ChatWorker()
    window = MainWindow(worker)
    window.show()

    def _shutdown() -> None:
        if worker.isRunning():
            worker.leave_room()
            worker.wait(2000)

    app.aboutToQuit.connect(_shutdown)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())