EMAIL_ADDRESSES_MESSAGE = (
    "Aby ste získali peniaze za OZ späť, kontaktujte študentskú radu toho internátu, "
    "kde ste platili. V liste sa predstavte a priložte doklad o platbe.\n\n"
    "<b>Zoznam e-mailových adries:</b>\n\n"
    "<b>Kontakt SR j9</b>\n"
    "rada.jedlikova9@gmail.com\n\n"
    "<b>Kontakty SR J5</b>\n"
    "srjedlikova5@gmail.com\n"
    "dominik.abahazi@intrak.sk\n\n"
    "<b>Kontakty SR J13</b>\n"
    "rada.jedlikova13@gmail.com\n"
    "srada@j13.sk\n\n"
    "<b>Kontakt SR BN</b>\n"
    "internat.bozenka@gmail.com\n\n"
    "<b>Kontakt SR FU</b>\n"
    "virostko.matus@gmail.com\n\n"
    "<b>Kontakt SR Rampova</b>\n"
    "internatr7@gmail.com\n\n"
    "<b>Kontakt BU13/31</b>\n"
    "peter.12059@gmail.com"
)

TEXTS = {
    "choose_lang": (
        "👋 Hello! / Dobrý deň!\n"
        "Please choose your language / Vyberte si jazyk."
    ),
    "help_en": (
        "ℹ️ <b>Support Bot Help</b>\n\n"
        "This bot connects you directly with our support team via private tickets.\n\n"
        "<b>Available commands:</b>\n"
        "/start — Choose language and register\n"
        "/help — Show this help message\n"
        "/new_ticket — Open a new support ticket\n"
        "/del — Delete your replied message from the active ticket\n"
        "/profile — Open profile settings\n"
        "/menu — Open the main menu\n"
        "/cancel — Cancel the current action\n\n"
        "<i>Note: You must complete registration (first and last name) before using support features.</i>"
    ),    "en": {
        "ask_first_name": (
            "Welcome to Support! 👋\n"
            "To get help we need your first name and last name.\n"
            "Without a valid name we can't open a ticket.\n\n"
            "Please enter your first name:"
        ),
        "ask_last_name": (
            "Thank you, <b>{first_name}</b>!\n"
            "Remember: without a valid first and last name we can't open a ticket or help you.\n\n"
            "Please enter your last name:"
        ),
        "invalid_name": (
            "⚠️ We can't help you without a valid first and last name. "
            "Letters only, 2–50 characters."
        ),
        "menu_title": (
            "<b>Main Menu</b>\n"
            "Hello, <b>{first_name} {last_name}</b>! Choose an option below:"
        ),
        "btn_new_ticket": "🗣️Write to PCKLUB🗣️",
        "no_active_ticket_prompt": (
            "Click on the button (Write to PCklub) if you want to contact us. "
            "If you have already submitted an application, please wait for a response (10 min)\n\n"
            "❗️PCKlub is a voluntary non-profit STUDENT organization that will not work 24/7.❗️"
        ),
        "btn_profile": "👤 Profile",
        "btn_guides": "📚 Guides",
        "btn_links": "🔗 Other links",
        "btn_back_menu": "⬅️ Back to menu",
        "btn_back_profile": "⬅️ Back to profile",
        "btn_back_links": "⬅️ Back to other links",
        "guides_text": "📚 <b>Guides</b>\n\nChoose a guide below:",
        "links_text": "🔗 <b>Other Links</b>\n\nChoose a link or contact option below:",
        "email_addresses_text": EMAIL_ADDRESSES_MESSAGE,
        "profile_text": (
            "👤 <b>Profile</b>\n\n"
            "• <b>Name:</b> {first_name} {last_name}\n"
            "• <b>Language:</b> English 🇬🇧"
        ),
        "btn_prof_lang": "🌐 Language",
        "btn_prof_name": "✏️ Name",
        "btn_prof_last_ticket": "🕓 Last ticket state",
        "enter_new_first_name": "✏️ Enter your new first name (2–50 letters):",
        "enter_new_last_name": "✏️ Enter your new last name (2–50 letters):",
        "profile_updated": "✅ Your name has been updated.",
        "no_tickets_yet": (
            "🕓 <b>Last Ticket State</b>\n\n"
            "You haven't created any support tickets yet."
        ),
        "last_ticket_info": (
            "🕓 <b>Last Ticket State</b>\n\n"
            "• <b>Ticket ID:</b> <code>#{ticket_id}</code>\n"
            "• <b>Status:</b> {status}\n"
            "• <b>Assigned agent:</b> {agent}"
        ),
        "status_open": "🟢 Open ({state})",
        "status_closed": "🔴 Closed ({state})",
        "agent_unassigned": "Waiting for an agent",
        "ticket_prompt": (
            "🎫 <b>New Ticket</b>\n"
            "Please type your message or describe your issue below.\n"
            "<i>Use /cancel if you want to discard this draft before sending.</i>"
        ),
        "ticket_created": (
            "🎫 <b>Ticket #{ticket_id} created</b>\n"
            "You can continue writing messages here — support will reply in this chat."
        ),
        "ticket_already_open": (
            "💬 You already have an active open ticket. Just send your message here "
            "or use /cancel to discard an unsent message."
        ),
        "ticket_taken_notify": "🙋‍♂️ Agent took your ticket.",
        "ticket_resolved_notify": "✅ <b>Ticket #{ticket_id} resolved</b>",
        "ticket_closed_notify": "🔴 Your support ticket <code>#{ticket_id}</code> has been closed.",
        "ticket_reopened_notify": "🔓 <b>Ticket #{ticket_id} reopened</b>",
        "btn_confirm_resolved": "✅ Issue resolved",
        "btn_reopen_ticket": "🔓 Reopen",
        "ticket_confirmed_by_user": "✅ Thank you! Ticket <code>#{ticket_id}</code> has been marked as resolved and closed.",
        "ticket_already_closed": "ℹ️ This ticket is already resolved.",
        "ticket_already_open_alert": "ℹ️ This ticket is already open.",
        "ticket_reopen_expired": "⚠️ Cannot reopen: more than {days} days have passed since resolution.",
        "ticket_reopen_other_active": "⚠️ You already have another active ticket (#{active_id}).",
        "ticket_auto_closed_notify": (
            "⏰ Your support ticket <code>#{ticket_id}</code> was automatically closed due to inactivity. "
            "If you still need help, you can open a new ticket via /new_ticket."
        ),
        "offline_autoreply": (
            "🌙 Our support is offline (22:00–10:00). "
            "We received your message and will reply after 10:00."
        ),
        "cancelled": "❌ Current action has been cancelled.",
        "nothing_to_cancel": "ℹ️ There is no active action to cancel.",
        "banned": (
            "🚫 You are banned from using support.\n"
            "• <b>Duration:</b> {duration}\n"
            "• <b>Reason:</b> {reason}"
        ),
        "unbanned": "✅ Your ban has been lifted. You can contact support again.",
        "del_reply_required": "⚠️ Reply to your own message that you want to delete.",
        "del_not_own_or_missing": "⚠️ You can only delete your own messages sent to support (or this message is already deleted).",
        "del_ticket_closed": "⚠️ You cannot delete messages in a closed ticket.",
        "del_failed": "⚠️ Failed to delete the message (it may be older than 48 hours).",
    },
    "sk": {
        "ask_first_name": (
            "Vitajte v podpore! 👋\n"
            "Aby sme vám mohli pomôcť, potrebujeme vaše meno a priezvisko.\n"
            "Bez platného mena nemôžeme vytvoriť tiket.\n\n"
            "Zadajte prosím svoje meno:"
        ),
        "ask_last_name": (
            "Ďakujeme, <b>{first_name}</b>!\n"
            "Pripomíname: bez platného mena a priezviska nemôžeme vytvoriť tiket ani vám pomôcť.\n\n"
            "Zadajte prosím svoje priezvisko:"
        ),
        "invalid_name": (
            "⚠️ Bez platného mena a priezviska vám nevieme pomôcť. "
            "Iba písmená, 2–50 znakov."
        ),
        "menu_title": (
            "<b>Hlavné menu</b>\n"
            "Dobrý deň, <b>{first_name} {last_name}</b>! Vyberte si možnosť nižšie:"
        ),
        "btn_new_ticket": "🗣️Write to PCKLUB🗣️",
        "no_active_ticket_prompt": (
            "Ak nás chcete kontaktovať, kliknite na tlačidlo (Napísať do PCklubu)."
            "Ak ste už odoslali žiadosť, počkajte prosím na odpoveď (10 min)\n\n"
            "❗️PCKlub je dobrovoľnícka nezisková ŠTUDENTSKÁ organizácia, ktorá nefunguje 24 hodín denne, 7 dní v týždni.❗️"
        ),
        "btn_profile": "👤 Profil",
        "btn_guides": "📚 Guides",
        "btn_links": "🔗 Other links",
        "btn_back_menu": "⬅️ Späť do menu",
        "btn_back_profile": "⬅️ Späť do profilu",
        "btn_back_links": "⬅️ Späť na ostatné odkazy",
        "guides_text": "📚 <b>Návody (Guides)</b>\n\nVyberte si návod nižšie:",
        "links_text": "🔗 <b>Ostatné odkazy (Other links)</b>\n\nVyberte si odkaz alebo kontakt nižšie:",
        "email_addresses_text": EMAIL_ADDRESSES_MESSAGE,
        "profile_text": (
            "👤 <b>Profil</b>\n\n"
            "• <b>Meno:</b> {first_name} {last_name}\n"
            "• <b>Jazyk:</b> Slovenčina 🇸🇰"
        ),
        "btn_prof_lang": "🌐 Language",
        "btn_prof_name": "✏️ Name",
        "btn_prof_last_ticket": "🕓 Last ticket state",
        "enter_new_first_name": "✏️ Zadajte nové meno (2–50 písmen):",
        "enter_new_last_name": "✏️ Zadajte nové priezvisko (2–50 písmen):",
        "profile_updated": "✅ Vaše meno bolo aktualizované.",
        "no_tickets_yet": (
            "🕓 <b>Stav posledného tiketu</b>\n\n"
            "Zatiaľ ste nevytvorili žiadny tiket podpory."
        ),
        "last_ticket_info": (
            "🕓 <b>Stav posledného tiketu</b>\n\n"
            "• <b>ID tiketu:</b> <code>#{ticket_id}</code>\n"
            "• <b>Stav:</b> {status}\n"
            "• <b>Priradený agent:</b> {agent}"
        ),
        "status_open": "🟢 Otvorený ({state})",
        "status_closed": "🔴 Uzavretý ({state})",
        "agent_unassigned": "Čaká na priradenie agenta",
        "ticket_prompt": (
            "🎫 <b>Nový tiket</b>\n"
            "Napíšte svoju správu alebo popíšte problém nižšie.\n"
            "<i>Použite /cancel, ak chcete koncept pred odoslaním zrušiť.</i>"
        ),
        "ticket_created": (
            "🎫 <b>Ticket #{ticket_id} created</b> (Tiket bol vytvorený)\n"
            "Môžete pokračovať v písaní správ tu — podpora vám odpovie v tomto chate."
        ),
        "ticket_already_open": (
            "💬 Už máte otvorený aktívny tiket. Stačí napísať správu sem "
            "alebo použiť /cancel na zrušenie neodoslanej správy."
        ),
        "ticket_taken_notify": "🙋‍♂️ Agent prevzal váš tiket.",
        "ticket_resolved_notify": "✅ <b>Ticket #{ticket_id} resolved</b> (Tiket bol vyriešený)",
        "ticket_closed_notify": "🔴 Váš tiket podpory <code>#{ticket_id}</code> bol uzavretý.",
        "ticket_reopened_notify": "🔓 <b>Ticket #{ticket_id} reopened</b> (Tiket bol znovu otvorený)",
        "btn_confirm_resolved": "✅ Problém vyriešený",
        "btn_reopen_ticket": "🔓 Reopen",
        "ticket_confirmed_by_user": "✅ Ďakujeme! Tiket <code>#{ticket_id}</code> bol označený ako vyriešený a uzavretý.",
        "ticket_already_closed": "ℹ️ Tento tiket je už vyriešený.",
        "ticket_already_open_alert": "ℹ️ Tento tiket je už otvorený.",
        "ticket_reopen_expired": "⚠️ Tiket nie je možné znovu otvoriť: uplynulo viac ako {days} dní.",
        "ticket_reopen_other_active": "⚠️ Už máte otvorený iný aktívny tiket (#{active_id}).",
        "ticket_auto_closed_notify": (
            "⏰ Váš tiket podpory <code>#{ticket_id}</code> bol automaticky uzavretý z dôvodu neaktivity. "
            "Ak stále potrebujete pomoc, vytvorte nový tiket cez /new_ticket."
        ),
        "offline_autoreply": (
            "🌙 Podpora je momentálne offline (22:00–10:00). "
            "Vašu správu sme prijali a odpovieme po 10:00."
        ),
        "cancelled": "❌ Aktuálna akcia bola zrušená.",
        "nothing_to_cancel": "ℹ️ Nie je žiadna aktívna akcia na zrušenie.",
        "banned": (
            "🚫 Máte zablokovaný prístup k podpore.\n"
            "• <b>Trvanie:</b> {duration}\n"
            "• <b>Dôvod:</b> {reason}"
        ),
        "unbanned": "✅ Vaše blokovanie bolo zrušené. Môžete opäť kontaktovať podporu.",
        "del_reply_required": "⚠️ Odpovedzte (Reply) na svoju správu, ktorú chcete vymazať.",
        "del_not_own_or_missing": "⚠️ Môžete vymazať iba svoje vlastné správy odoslané podpore (alebo už bola vymazaná).",
        "del_ticket_closed": "⚠️ Správy v uzavretom tikete nie je možné vymazať.",
        "del_failed": "⚠️ Správu sa nepodarilo vymazať (môže byť staršia ako 48 hodín).",
    },
}
