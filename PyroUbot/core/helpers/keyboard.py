"""Pengganti kecil ``pykeyboard.InlineKeyboard`` tanpa dependensi luar."""

from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup


class InlineKeyboard(InlineKeyboardMarkup):
    """Keyboard inline dengan ``add()`` dan ``row()`` seperti pykeyboard."""

    def __init__(self, row_width: int = 3):
        self.inline_keyboard = []
        super().__init__(inline_keyboard=self.inline_keyboard)
        self.row_width = row_width

    def add(self, *buttons: InlineKeyboardButton):
        self.inline_keyboard = [
            list(buttons[i : i + self.row_width])
            for i in range(0, len(buttons), self.row_width)
        ]

    def row(self, *buttons: InlineKeyboardButton):
        self.inline_keyboard.append(list(buttons))
