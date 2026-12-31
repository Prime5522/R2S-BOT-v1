import random, string, pytz, asyncio, re
from datetime import datetime, timedelta
from pyrogram.enums import ParseMode
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from config import *
from Script import script
from database import db, get_db
from utils import temp, logger, looks_like_link_code, str_to_b64, is_bot_staff


def _k(bot, userid: int):
    """✨ ক্যাশ-কি = (bot_id, userid): এক বটে ভেরিফাই করলে অন্য ক্লোনে ভেরিফায়েড দেখাবে না"""
    return (int(getattr(bot, "bot_id", 0) or 0), int(userid))


# -------------------------- TOKEN VALIDITY CHECK --------------------------
async def check_token(bot, userid: int, token: str):
    """টোকেন ঠিক ও অব্যবহৃত হলে তার তথ্য (owner_uid, file_id) রিটার্ন করে, নইলে None"""
    cur_db = get_db(bot)
    doc = await cur_db.consume_verify_token(int(userid), token)
    if doc:
        entry = temp.TOKENS.get(_k(bot, userid), {}).get(token)
        if entry:
            entry["used"] = True
        return {"owner": int(doc["owner_uid"]), "file": str(doc["file_id"])}

    entry = temp.TOKENS.get(_k(bot, userid), {}).get(token)
    if entry and not entry["used"]:
        entry["used"] = True
        return entry
    return None


# -------------------------- TOKEN GENERATOR --------------------------
async def get_token(bot, userid: int, link: str, owner_uid: int, file_id) -> str:
    cur_db = get_db(bot)   # ✨ মূল বট হলে মূল db, ক্লোন হলে ক্লোনের নিজস্ব db
    token = "".join(random.choices(string.ascii_letters + string.digits, k=7))

    # ✨ মেমোরি + ডাটাবেস দুই জায়গাতেই সেভ — বট রিস্টার্ট হলেও টোকেন নষ্ট হবে না
    temp.TOKENS.setdefault(_k(bot, userid), {})[token] = {
        "used": False, "owner": int(owner_uid), "file": str(file_id),
    }
    try:
        await cur_db.save_verify_token(userid, token, owner_uid, str(file_id))
    except Exception as e:
        logger.warning(f"Failed to persist verify token: {e}")

    full_link = f"{link}verify-{userid}-{token}"

    owner = await cur_db.get_user(owner_uid)
    return await cur_db.get_verify_link(owner, full_link)


# -------------------------- GET VERIFICATION STATUS --------------------------
async def get_verify_status(bot, userid: int) -> dict | None:
    cur_db = get_db(bot)
    key = _k(bot, userid)
    status = temp.VERIFIED.get(key)
    if not status:
        status = await cur_db.get_verified(userid)
    if status:
        temp.VERIFIED[key] = status
    return status


# -------------------------- UPDATE VERIFICATION STATUS --------------------------
async def update_verify_status(bot, userid: int, date_temp: str, time_temp: str):
    cur_db = get_db(bot)
    status = await get_verify_status(bot, userid) or {}
    status["date"] = date_temp
    status["time"] = time_temp
    temp.VERIFIED[_k(bot, userid)] = status
    await cur_db.update_verification(userid, date_temp, time_temp)


# -------------------------- VERIFY USER --------------------------
async def verify_user(bot, userid: int, token: str, owner_uid: int):
    cur_db = get_db(bot)   # ✨ মূল বট হলে মূল db, ক্লোন হলে ক্লোনের নিজস্ব db
    if token in temp.TOKENS.get(_k(bot, userid), {}):
        temp.TOKENS[_k(bot, userid)][token]["used"] = True

    uinfo = await cur_db.get_user(owner_uid)
    expire_seconds = int(uinfo.get("verify_expire") or VERIFY_EXPIRE or 600)

    tz = pytz.timezone("Asia/Kolkata")
    expiry = datetime.now(tz) + timedelta(seconds=expire_seconds)

    await update_verify_status(
        bot,
        userid,
        expiry.strftime("%Y-%m-%d"),
        expiry.strftime("%H:%M:%S")
    )


# -------------------------- CHECK USER VERIFICATION --------------------------
async def check_verification(bot, userid: int) -> bool:
    tz = pytz.timezone("Asia/Kolkata")
    now = datetime.now(tz)
    current_time = now.time().replace(microsecond=0)
    today = now.date()

    status = await get_verify_status(bot, userid)
    if not status:
        return False

    try:
        exp_date = datetime.strptime(status["date"], "%Y-%m-%d").date()
        exp_time = datetime.strptime(status["time"], "%H:%M:%S").time()
    except Exception as e:
        logger.error(f"Invalid verification time format: {e}")
        return False

    return not (exp_date < today or (exp_date == today and exp_time < current_time))


# -------------------------- VERIFY CASE HANDLER --------------------------
async def handle_verify_case(client, message, raw: str):
    cur_db = get_db(client)   # ✨ মূল বট হলে মূল db, ক্লোন হলে ক্লোনের নিজস্ব db
    try:
        _, userid, token = raw.split("-", 2)
        uid_int = int(userid)
    except Exception:
        return await message.reply_text("<b>⚠️ Invalid or expired link. Try again!</b>")

    # ✅ link misuse রোখা
    if str(message.from_user.id) != str(userid):
        return await message.reply_text("<b>⚠️ This link is not for you!</b>")

    # ✅ ইউজার DB-তে না থাকলে যোগ করা
    if not await cur_db.is_user_exist(uid_int):
        await cur_db.add_user(uid_int, message.from_user.first_name or "Unknown")

    # ✅ token validity check (DB + মেমোরি)
    entry = await check_token(client, uid_int, token)
    if not entry:
        return await message.reply_text("<b>⚠️ Link expired or already used!</b>")
    owner_uid, file_id = entry["owner"], entry["file"]

    # ✅ সবার আগে ইউজারকে ভেরিফায়েড মার্ক করা (যাতে ছবি পাঠাতে সমস্যা হলেও ভেরিফাই নষ্ট না হয়)
    await verify_user(client, uid_int, token, owner_uid)

    # ✅ verified হওয়ার পর ফাইল বাটন দেওয়া
    bot_username = getattr(client, "username", None) or (await client.get_me()).username
    if looks_like_link_code(file_id):
        file_url = f"https://t.me/{bot_username}?start={file_id}"
    else:
        file_url = f"https://t.me/{bot_username}?start=file_{str_to_b64(f'{owner_uid}:{file_id}')}"

    btn = InlineKeyboardMarkup([[
        InlineKeyboardButton("Cʟɪᴄᴋ Hᴇʀᴇ Tᴏ Gᴇᴛ Fɪʟᴇ..🍁", url=file_url)
    ]])
    caption = script.VERIFIED_COMPLETE_TEXT.format(message.from_user.mention)

    if VERIFY_IMG:
        try:
            await message.reply_photo(photo=VERIFY_IMG, caption=caption, reply_markup=btn)
        except Exception:
            await message.reply_text(caption, reply_markup=btn, disable_web_page_preview=True)
    else:
        await message.reply_text(caption, reply_markup=btn, disable_web_page_preview=True)

    # ✅ log channel বের করা (owner DB থেকে), fallback = LOG_CHANNEL
    owner = await cur_db.get_user(owner_uid)
    log_channel = owner.get("log_channel") or LOG_CHANNEL

    try:
        if log_channel:
            await client.send_message(
                log_channel,
                script.VERIFIED_LOG_TEXT.format(
                    message.from_user.mention,
                    message.from_user.id,
                    datetime.now(pytz.timezone("Asia/Kolkata")).strftime("%d %B %Y")
                )
            )
    except Exception as e:
        logger.warning(f"Verification log send failed ({log_channel}): {e}")
    return True


async def _delete_verify_prompt_later(prompt_msg, user_msg, delay: int = 600):
    await asyncio.sleep(delay)
    for m in (prompt_msg, user_msg):
        try:
            await m.delete()
        except Exception:
            pass


# -------------------------- VERIFICATION ENTRY -------------------------- #
async def primexbots_verification(client, message, owner_uid: int = None, file_id="0"):
    cur_db = get_db(client)   # ✨ মূল বট হলে মূল db, ক্লোন হলে ক্লোনের নিজস্ব db
    user_id = message.from_user.id

    # ✨ বটের ওনার/মডারেটর/অ্যাডমিন এবং অ্যাক্টিভ প্রিমিয়াম ইউজারদের ভেরিফিকেশন লাগবে না
    if is_bot_staff(client, user_id):
        return True
    if await cur_db.is_premium(user_id):
        return True

    owner = await cur_db.get_user(owner_uid)
    download = owner.get("how_to_download") or HOW_TO_VERIFY
    verify = owner.get("verify", VERIFY)

    if verify and not await check_verification(client, user_id):
        bot_username = getattr(client, "username", None) or (await client.get_me()).username
        verify_url = await get_token(
            client,
            user_id,
            f"https://t.me/{bot_username}?start=",
            owner_uid,
            file_id
        )

        row1 = [InlineKeyboardButton("✅️ ᴠᴇʀɪғʏ ✅️", url=verify_url)]
        if download and re.match(r"^https?://\S+$", str(download).strip()):
            row1.append(InlineKeyboardButton("⁉️ ʜᴏᴡ ᴛᴏ ᴠᴇʀɪғʏ ⁉️", url=str(download).strip()))

        btn = [
            row1,
            [
                InlineKeyboardButton(
                    "😁 ʙᴜʏ ꜱᴜʙꜱᴄʀɪᴘᴛɪᴏɴ - ɴᴏ ɴᴇᴇᴅ ᴛᴏ ᴠᴇʀɪғʏ 😁",
                    callback_data='seeplans'
                )
            ]
        ]

        d = await message.reply_text(
            text=script.VERIFICATION_TEXT.format(message.from_user.mention),
            protect_content=False,
            reply_markup=InlineKeyboardMarkup(btn),
            disable_web_page_preview=True,
            parse_mode=ParseMode.HTML
        )

        asyncio.create_task(_delete_verify_prompt_later(d, message, delay=600))
        return False

    return True
