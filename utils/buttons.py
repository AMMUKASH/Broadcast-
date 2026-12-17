from pyrogram.types import InlineKeyboardButton

try:
    from pyrogram.enums import ButtonStyle

    BTN_BLUE = ButtonStyle.PRIMARY
    BTN_RED = ButtonStyle.DANGER
    BTN_GREEN = ButtonStyle.SUCCESS
except ImportError:
    BTN_BLUE = None
    BTN_RED = None
    BTN_GREEN = None


def styled_btn(
    text: str, callback_data: str, style=None
) -> InlineKeyboardButton:
    if style is not None:
        try:
            return InlineKeyboardButton(
                text, callback_data=callback_data, style=style
            )
        except TypeError:
            pass
    return InlineKeyboardButton(text, callback_data=callback_data)
