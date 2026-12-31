import html
import secrets
import time
from datetime import datetime
from types import SimpleNamespace

import pytz
from pyrogram import Client, filters
from pyrogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

from config import ADMINS
from database import get_db, get_clone_database
from database.clonedb import clone_db, has_clone_access, is_owner
from utils import (
    _admin_ids,
    is_bot_staff,
    resolve_user_ref,
    parse_premium_duration,
    premium_left_text,
    format_contact_url,
    PERMANENT_EXPIRY,
    mod_is_permanent,
    sc,
)
from plugins.clone import (
    set_pending_input,
    clear_pending_input,
    resolve_target_db,
    send_or_edit_text,
)

MAX_PACKAGES = 12


async def _staff(_, client, message):
    return bool(message.from_user) and is_bot_staff(client, message.from_user.id)

staff_filter = filters.create(_staff)


def _sfx(target_uid: int, clone_bot_id: int = None) -> str:
    return f"{target_uid}#{clone_bot_id}" if clone_bot_id else f"{target_uid}"


def _back_cb(target_uid: int, clone_bot_id: int = None) -> str:
    return f"manage_clone#{clone_bot_id}" if clone_bot_id else f"settings#{target_uid}"


def _parse_target(data: str, fallback_uid: int):
    parts = data.split("#")
    target_uid = int(parts[1]) if len(parts) > 1 and parts[1] else fallback_uid
    clone_bot_id = int(parts[2]) if len(parts) > 2 and parts[2] else None
    return target_uid, clone_bot_id


async def _check_access(user_id: int, clone_bot_id: int = None):
    """রিটার্ন: (অ্যাক্সেস আছে কিনা, মূল ওনার/অ্যাডমিন কিনা, clone_doc)"""
    if clone_bot_id:
        doc = await clone_db.get_clone(int(clone_bot_id))
        if not doc or not has_clone_access(doc, user_id):
            return False, False, None
        return True, is_owner(doc, user_id), doc
    if int(user_id) in _admin_ids():
        return True, True, None
    return False, False, None


# ================= ✨ USER SIDE: BUY / VIEW PLANS ✨ =================

async def build_seeplans_content(client: Client):
    cur_db = get_db(client)
    if getattr(client, "is_clone", False):
        owner_uid = int(client.owner_id)
        fallback_ref = f"<a href='tg://user?id={owner_uid}'>the bot owner</a>"
        fallback_url = f"tg://user?id={owner_uid}"
    else:
        owner_uid = int(_admin_ids()[0])
        fallback_ref = f"<a href='tg://user?id={owner_uid}'>the bot admin</a>"
        fallback_url = f"tg://user?id={owner_uid}"

    settings = await cur_db.get_user(owner_uid)
    packages = settings.get("premium_packages") or []
    contact_raw = settings.get("premium_contact")
    note = settings.get("premium_note")

    text = (
        "<b>💎 Premium Access</b>\n"
        "<code>━━━━━━━━━━━━━━━━━━━━</code>\n\n"
        "<blockquote>Skip the verification step and get your files instantly, every time.</blockquote>\n\n"
        "✨ <b>Benefits</b>\n"
        "• No token verification\n"
        "• Direct file access\n"
        "• Priority support\n"
    )

    if packages:
        text += "\n📦 <b>Available Packages</b>\n"
        for pkg in packages:
            lbl = html.escape(str(pkg.get("label", "Plan")))
            prc = html.escape(str(pkg.get("price", "")))
            text += f"• <b>{lbl}</b> — <code>{prc}</code>\n"

    if note:
        text += f"\n💳 <b>Payment Details</b>\n<blockquote>{html.escape(str(note))}</blockquote>\n"

    contact_url = format_contact_url(contact_raw) if contact_raw else None
    if contact_raw and contact_url and str(contact_raw).strip().startswith("@"):
        text += f"\n📩 To get Premium, contact {html.escape(str(contact_raw).strip())}."
    else:
        text += f"\n📩 To get Premium, please contact {fallback_ref}."

    buttons = []
    btn_url = contact_url or fallback_url
    if btn_url:
        buttons.append([InlineKeyboardButton("💬 Contact to Buy", url=btn_url)])
    buttons.append([InlineKeyboardButton("❌ Close", callback_data="close_data")])
    return text, InlineKeyboardMarkup(buttons)


# ================= ✨ ADMIN / OWNER: PACKAGE BUILDER PANEL ✨ =================

async def build_premium_panel(cur_db, target_uid: int, clone_bot_id: int = None, viewer_is_owner: bool = True):
    sfx = _sfx(target_uid, clone_bot_id)
    back_cb = _back_cb(target_uid, clone_bot_id)
    settings = await cur_db.get_user(target_uid)
    packages = settings.get("premium_packages") or []
    contact = settings.get("premium_contact")
    note = settings.get("premium_note")
    prem_users = await cur_db.premium_count()

    text = (
        f"<b>💎 {sc('Premium & Packages')}</b>\n"
        "<code>━━━━━━━━━━━━━━━━━━━━</code>\n\n"
        f"👥 <b>Active Premium Users:</b> <code>{prem_users}</code>\n"
        f"📞 <b>Contact:</b> <code>{html.escape(str(contact)) if contact else 'Default (Owner profile)'}</code>\n"
        f"💳 <b>Payment Note:</b> {'Set ✅' if note else 'Not set'}\n\n"
        "<b>📦 Packages:</b>\n"
    )
    if packages:
        for i, p in enumerate(packages, 1):
            text += f"{i}. <b>{html.escape(str(p.get('label', '')))}</b> — <code>{html.escape(str(p.get('price', '')))}</code>\n"
    else:
        text += "<i>No packages added yet. Tap Add Package below!</i>\n"

    if note:
        text += f"\n<b>Current Payment Note:</b>\n<blockquote>{html.escape(str(note))}</blockquote>\n"

    text += (
        "\n💡 <i>To activate a user, send inside the bot:</i>\n"
        "<code>/addpremium user_id 30d</code> (or <code>1mo</code>, <code>lifetime</code>)"
    )

    buttons = [
        [
            InlineKeyboardButton("➕ Add Package", callback_data=f"prem_addpkg#{sfx}"),
            InlineKeyboardButton("🗑 Remove Package", callback_data=f"prem_delpkg_list#{sfx}"),
        ],
    ]
    if viewer_is_owner:
        buttons.append([
            InlineKeyboardButton("📞 Set Contact", callback_data=f"prem_contact#{sfx}"),
            InlineKeyboardButton("💳 Payment Note", callback_data=f"prem_note#{sfx}"),
        ])
    buttons.append([InlineKeyboardButton(f"👥 Premium Users ({prem_users})", callback_data=f"prem_users#{sfx}")])
    buttons.append([InlineKeyboardButton("« Back", callback_data=back_cb)])
    return text, InlineKeyboardMarkup(buttons)


async def show_premium_panel(target, cur_db, target_uid: int, clone_bot_id: int = None, viewer_is_owner: bool = True):
    text, markup = await build_premium_panel(cur_db, target_uid, clone_bot_id, viewer_is_owner)
    return await send_or_edit_text(target, text, markup)


# ================= ✨ PANEL CALLBACKS ✨ =================

@Client.on_callback_query(filters.regex(r"^prem_"), group=-1)
async def premium_panel_callbacks(client: Client, query: CallbackQuery):
    data = query.data
    user_id = query.from_user.id

    if data.startswith("prem_delpkg#"):
        parts = data.split("#")
        pkg_id = parts[1]
        target_uid = int(parts[2])
        clone_bot_id = int(parts[3]) if len(parts) > 3 and parts[3] else None
        ok, is_own, _ = await _check_access(user_id, clone_bot_id)
        if not ok:
            await query.answer("⚠️ Access denied!", show_alert=True)
            return query.stop_propagation()
        cur_db = await resolve_target_db(client, clone_bot_id)
        settings = await cur_db.get_user(target_uid)
        pkgs = [p for p in (settings.get("premium_packages") or []) if p.get("id") != pkg_id]
        await cur_db.update_user_info(target_uid, {"premium_packages": pkgs})
        await query.answer("🗑 Package removed!")
        await show_premium_panel(query, cur_db, target_uid, clone_bot_id, is_own)
        return query.stop_propagation()

    target_uid, clone_bot_id = _parse_target(data, user_id)
    ok, is_own, _ = await _check_access(user_id, clone_bot_id)
    if not ok:
        await query.answer("⚠️ Access denied!", show_alert=True)
        return query.stop_propagation()

    cur_db = await resolve_target_db(client, clone_bot_id)
    sfx = _sfx(target_uid, clone_bot_id)
    panel_cb = f"prem_panel#{sfx}"

    if data.startswith("prem_panel#"):
        await clear_pending_input(client, user_id)
        await show_premium_panel(query, cur_db, target_uid, clone_bot_id, is_own)

    elif data.startswith("prem_addpkg#"):
        settings = await cur_db.get_user(target_uid)
        if len(settings.get("premium_packages") or []) >= MAX_PACKAGES:
            await query.answer(f"⚠️ Maximum {MAX_PACKAGES} packages allowed.", show_alert=True)
            return query.stop_propagation()
        await set_pending_input(
            client, user_id, action="prem_pkg_dur", back_cb=panel_cb,
            data={"target_uid": target_uid, "clone_bot_id": clone_bot_id},
        )
        await send_or_edit_text(
            query,
            "<b>➕ Add Premium Package (Step 1/2)</b>\n\n"
            "Send the <b>duration</b> of the package.\n\n"
            "<b>Examples:</b>\n"
            "• <code>7d</code> → 7 Days\n"
            "• <code>1mo</code> → 1 Month\n"
            "• <code>6mo</code> → 6 Months\n"
            "• <code>1y</code> → 1 Year\n"
            "• <code>lifetime</code> → Lifetime\n\n"
            "Send /cancel to cancel.",
            InlineKeyboardMarkup([[InlineKeyboardButton("« Back", callback_data=panel_cb)]]),
        )

    elif data.startswith("prem_delpkg_list#"):
        settings = await cur_db.get_user(target_uid)
        pkgs = settings.get("premium_packages") or []
        if not pkgs:
            await query.answer("ℹ️ No packages to remove.", show_alert=True)
            return query.stop_propagation()
        btns = [
            [InlineKeyboardButton(
                f"🗑 {p.get('label', 'Plan')} — {p.get('price', '')}",
                callback_data=f"prem_delpkg#{p['id']}#{sfx}",
            )]
            for p in pkgs
        ]
        btns.append([InlineKeyboardButton("« Back", callback_data=panel_cb)])
        await send_or_edit_text(
            query, "<b>🗑 Remove Package</b>\n\nTap a package below to delete it:",
            InlineKeyboardMarkup(btns),
        )

    elif data.startswith("prem_contact#"):
        if not is_own:
            await query.answer("⚠️ Only the clone owner can change contact details.", show_alert=True)
            return query.stop_propagation()
        await set_pending_input(
            client, user_id, action="prem_contact", back_cb=panel_cb,
            data={"target_uid": target_uid, "clone_bot_id": clone_bot_id},
        )
        btns = []
        settings = await cur_db.get_user(target_uid)
        if settings.get("premium_contact"):
            btns.append([InlineKeyboardButton("♻️ Reset to Default", callback_data=f"prem_clearcontact#{sfx}")])
        btns.append([InlineKeyboardButton("« Back", callback_data=panel_cb)])
        await send_or_edit_text(
            query,
            "<b>📞 Set Contact for Buyers</b>\n\n"
            "Send your Telegram <b>@username</b> or a <b>t.me link</b>.\n"
            "<b>Example:</b> <code>@Prime_Nayem</code> or <code>https://t.me/Prime_Support_group</code>\n\n"
            "Send /cancel to cancel.",
            InlineKeyboardMarkup(btns),
        )

    elif data.startswith("prem_clearcontact#"):
        if not is_own:
            await query.answer("⚠️ Only the clone owner can change contact details.", show_alert=True)
            return query.stop_propagation()
        await clear_pending_input(client, user_id)
        await cur_db.update_user_info(target_uid, {"premium_contact": None})
        await query.answer("♻️ Contact reset to default.")
        await show_premium_panel(query, cur_db, target_uid, clone_bot_id, is_own)

    elif data.startswith("prem_note#"):
        if not is_own:
            await query.answer("⚠️ Only the clone owner can change payment details.", show_alert=True)
            return query.stop_propagation()
        await set_pending_input(
            client, user_id, action="prem_note", back_cb=panel_cb,
            data={"target_uid": target_uid, "clone_bot_id": clone_bot_id},
        )
        btns = []
        settings = await cur_db.get_user(target_uid)
        if settings.get("premium_note"):
            btns.append([InlineKeyboardButton("🗑 Clear Payment Note", callback_data=f"prem_clearnote#{sfx}")])
        btns.append([InlineKeyboardButton("« Back", callback_data=panel_cb)])
        await send_or_edit_text(
            query,
            "<b>💳 Set Payment Details</b>\n\n"
            "Write your payment instructions in plain text (no HTML needed).\n\n"
            "<b>Example:</b>\n"
            "<code>bKash / Nagad: 017xxxxxxxx (Send Money)\nSend screenshot after payment.</code>\n\n"
            "Send /cancel to cancel.",
            InlineKeyboardMarkup(btns),
        )

    elif data.startswith("prem_clearnote#"):
        if not is_own:
            await query.answer("⚠️ Only the clone owner can change payment details.", show_alert=True)
            return query.stop_propagation()
        await clear_pending_input(client, user_id)
        await cur_db.update_user_info(target_uid, {"premium_note": None})
        await query.answer("🗑 Payment note cleared.")
        await show_premium_panel(query, cur_db, target_uid, clone_bot_id, is_own)

    elif data.startswith("prem_users#"):
        users = await cur_db.get_all_premium()
        if not users:
            text = "<b>👥 Active Premium Users</b>\n\nNo active premium users right now."
        else:
            lines = []
            for i, u in enumerate(users[:30], 1):
                uname = html.escape(str(u.get("name") or u["user_id"]))
                plan = f" ({html.escape(str(u['plan_name']))})" if u.get("plan_name") else ""
                lines.append(f"{i}. {uname} [<code>{u['user_id']}</code>]{plan} — ⏳ {premium_left_text(u['expires_at'])}")
            text = f"<b>👥 Active Premium Users ({len(users)})</b>\n\n" + "\n".join(lines)
            if len(users) > 30:
                text += f"\n\n<i>...and {len(users) - 30} more. Use /premiumlist inside the bot for the full list.</i>"
        await send_or_edit_text(
            query, text, InlineKeyboardMarkup([[InlineKeyboardButton("« Back", callback_data=panel_cb)]])
        )

    query.stop_propagation()


# ================= ✨ PANEL TEXT INPUT HANDLER ✨ =================

async def handle_premium_input(client: Client, message: Message, state_key, state: dict, pending_inputs: dict):
    action = state["action"]
    data = state.get("data", {})
    back_cb = state.get("back_cb", "start")
    target_uid = int(data["target_uid"])
    clone_bot_id = data.get("clone_bot_id")
    cur_db = await resolve_target_db(client, clone_bot_id)
    back_markup = InlineKeyboardMarkup([[InlineKeyboardButton("« Back", callback_data=back_cb)]])
    _, is_own, _ = await _check_access(message.from_user.id, clone_bot_id)

    if action == "prem_pkg_dur":
        if not message.text:
            return await message.reply_text("❌ Send a valid duration like <code>7d</code>, <code>1mo</code> or <code>lifetime</code>.", reply_markup=back_markup)
        try:
            seconds, label = parse_premium_duration(message.text)
        except Exception:
            return await message.reply_text(
                "❌ Invalid duration. Examples: <code>7d</code>, <code>1mo</code>, <code>1y</code>, <code>lifetime</code>.",
                reply_markup=back_markup,
            )
        pending_inputs[state_key] = {
            "action": "prem_pkg_price",
            "back_cb": back_cb,
            "data": {"target_uid": target_uid, "clone_bot_id": clone_bot_id, "seconds": seconds, "label": label},
        }
        return await message.reply_text(
            f"<b>➕ Add Package (Step 2/2)</b>\n\n"
            f"Duration: <b>{label}</b>\n"
            "Now send the <b>price</b> (example: <code>৳100</code>, <code>₹99</code>, <code>$2</code>):",
            reply_markup=back_markup,
        )

    if action == "prem_pkg_price":
        if not message.text:
            return await message.reply_text("❌ Send the price as text (e.g. <code>৳100</code>).", reply_markup=back_markup)
        price = message.text.strip()[:40]
        pending_inputs.pop(state_key, None)
        settings = await cur_db.get_user(target_uid)
        pkgs = list(settings.get("premium_packages") or [])
        pkgs.append({
            "id": secrets.token_hex(4),
            "seconds": int(data["seconds"]),
            "label": data["label"],
            "price": price,
        })
        await cur_db.update_user_info(target_uid, {"premium_packages": pkgs})
        await message.reply_text(f"✅ Package added: <b>{html.escape(data['label'])}</b> — <code>{html.escape(price)}</code>")
        return await show_premium_panel(message, cur_db, target_uid, clone_bot_id, is_own)

    if action == "prem_contact":
        if not message.text or not format_contact_url(message.text):
            return await message.reply_text(
                "❌ Send a valid <b>@username</b> or <b>https://t.me/...</b> link.",
                reply_markup=back_markup,
            )
        pending_inputs.pop(state_key, None)
        await cur_db.update_user_info(target_uid, {"premium_contact": message.text.strip()})
        await message.reply_text("✅ Contact updated!")
        return await show_premium_panel(message, cur_db, target_uid, clone_bot_id, is_own)

    if action == "prem_note":
        if not message.text:
            return await message.reply_text("❌ Send your payment instructions as text.", reply_markup=back_markup)
        pending_inputs.pop(state_key, None)
        await cur_db.update_user_info(target_uid, {"premium_note": message.text.strip()[:500]})
        await message.reply_text("✅ Payment note updated!")
        return await show_premium_panel(message, cur_db, target_uid, clone_bot_id, is_own)


# ================= ✨ BOT COMMANDS: /addpremium /delpremium /premiumlist /myplan ✨ =================

async def _resolve_user_and_duration(client: Client, message: Message):
    args = message.command[1:]
    if len(args) >= 2:
        fake = SimpleNamespace(text=args[0], forward_from=None, forward_origin=None, forward_date=None)
        target = await resolve_user_ref(client, fake)
        dur_text = " ".join(args[1:])
        return target, dur_text
    if len(args) == 1 and message.reply_to_message:
        target = await resolve_user_ref(client, message.reply_to_message)
        return target, args[0]
    return None, None


@Client.on_message(filters.command("addpremium") & filters.private & staff_filter)
async def add_premium_cmd(client: Client, message: Message):
    target, dur_text = await _resolve_user_and_duration(client, message)
    if not target or not dur_text:
        return await message.reply_text(
            "<b>Usage:</b>\n"
            "<code>/addpremium 123456789 30d</code>\n"
            "<code>/addpremium @username 1mo</code>\n"
            "<code>/addpremium 123456789 lifetime</code>\n\n"
            "Or reply to a forwarded message of the user with <code>/addpremium 30d</code>"
        )
    if target.get("is_bot"):
        return await message.reply_text("⚠️ You can't add a bot as premium.")

    try:
        seconds, label = parse_premium_duration(dur_text)
    except Exception:
        return await message.reply_text(
            "❌ Invalid duration. Examples: <code>7d</code>, <code>1mo</code>, <code>1y</code>, <code>lifetime</code>"
        )

    uid = int(target["id"])
    expires_at = float(PERMANENT_EXPIRY) if seconds == 0 else time.time() + seconds
    cur_db = get_db(client)
    await cur_db.add_premium(uid, expires_at, added_by=message.from_user.id, plan_name=label, name=target["name"])

    exp_str = "♾ Lifetime" if seconds == 0 else datetime.fromtimestamp(expires_at, pytz.timezone("Asia/Kolkata")).strftime("%d %b %Y, %I:%M %p IST")
    await message.reply_text(
        f"💎 <b>Premium Activated!</b>\n\n"
        f"👤 <b>User:</b> {target['mention']} (<code>{uid}</code>)\n"
        f"⏳ <b>Plan:</b> {label}\n"
        f"📅 <b>Valid Until:</b> <code>{exp_str}</code>"
    )
    try:
        await client.send_message(
            uid,
            f"🎉 <b>Congratulations! Your Premium Plan is Active!</b>\n\n"
            f"⏳ <b>Plan:</b> {label}\n"
            f"📅 <b>Valid Until:</b> <code>{exp_str}</code>\n\n"
            "✨ You can now get all files directly without verification! Use /myplan anytime to check.",
        )
    except Exception:
        pass


@Client.on_message(filters.command("delpremium") & filters.private & staff_filter)
async def del_premium_cmd(client: Client, message: Message):
    target = None
    if len(message.command) > 1:
        fake = SimpleNamespace(text=message.command[1], forward_from=None, forward_origin=None, forward_date=None)
        target = await resolve_user_ref(client, fake)
    elif message.reply_to_message:
        target = await resolve_user_ref(client, message.reply_to_message)

    if not target:
        return await message.reply_text(
            "<b>Usage:</b>\n<code>/delpremium 123456789</code>\n<code>/delpremium @username</code>"
        )
    uid = int(target["id"])
    if await get_db(client).remove_premium(uid):
        await message.reply_text(f"✅ <b>Premium Removed:</b> {target['mention']} (<code>{uid}</code>)")
    else:
        await message.reply_text(f"ℹ️ <code>{uid}</code> does not have an active premium plan.")


@Client.on_message(filters.command("premiumlist") & filters.private & staff_filter)
async def premium_list_cmd(client: Client, message: Message):
    users = await get_db(client).get_all_premium()
    if not users:
        return await message.reply_text("ℹ️ No active premium users.")

    lines = []
    for i, u in enumerate(users, 1):
        uname = html.escape(str(u.get("name") or u["user_id"]))
        plan = f" ({html.escape(str(u['plan_name']))})" if u.get("plan_name") else ""
        lines.append(f"{i}. {uname} [<code>{u['user_id']}</code>]{plan} — ⏳ {premium_left_text(u['expires_at'])}")

    chunk = f"💎 <b>Active Premium Users ({len(users)})</b>\n\n"
    for line in lines:
        if len(chunk) + len(line) + 1 > 3900:
            await message.reply_text(chunk)
            chunk = ""
        chunk += line + "\n"
    if chunk.strip():
        await message.reply_text(chunk)


@Client.on_message(filters.command("myplan") & filters.private)
async def my_plan_cmd(client: Client, message: Message):
    uid = message.from_user.id
    if is_bot_staff(client, uid):
        return await message.reply_text(
            "👑 <b>Staff / Owner Access</b>\n\nYou have unlimited verification-free access on this bot."
        )

    doc = await get_db(client).get_premium(uid)
    if doc:
        exp = float(doc["expires_at"])
        exp_str = "♾ Lifetime" if mod_is_permanent(exp) else datetime.fromtimestamp(exp, pytz.timezone("Asia/Kolkata")).strftime("%d %b %Y, %I:%M %p IST")
        plan = html.escape(str(doc.get("plan_name") or "Premium"))
        return await message.reply_text(
            "💎 <b>Your Premium Plan</b>\n"
            "<code>━━━━━━━━━━━━━━━━━━━━</code>\n\n"
            f"✅ <b>Status:</b> Active\n"
            f"📦 <b>Plan:</b> {plan}\n"
            f"⏳ <b>Remaining:</b> {premium_left_text(exp)}\n"
            f"📅 <b>Expires:</b> <code>{exp_str}</code>"
        )

    await message.reply_text(
        "ℹ️ <b>You don't have an active Premium plan.</b>\n\n"
        f"Your User ID: <code>{uid}</code>\n"
        "Tap below to see available packages:",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💎 View Premium Plans", callback_data="seeplans")]]),
    )
