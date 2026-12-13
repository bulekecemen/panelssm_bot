"""Teks antarmuka bot dalam beberapa bahasa.

Bahasa yang tersedia: Indonesia (id), English (en), Melayu (ms), dan 中文 (zh).
Bahasa disimpan per pengguna di kolom ``users.lang``.

Yang diterjemahkan: label tombol menu utama dan layar-layar baru (bahasa,
saldo, notifikasi stok). Nama layanan, katalog, dan teks dari admin tetap
memakai bahasa aslinya.
"""

from __future__ import annotations

DEFAULT_LANG = "id"

# Kode bahasa -> label tombol pemilih bahasa.
LANGS: "dict[str, str]" = {
    "id": "🇮🇩 Indonesia",
    "en": "🇬🇧 English",
    "ms": "🇲🇾 Melayu",
    "zh": "🇨🇳 中文",
}

STRINGS: "dict[str, dict[str, str]]" = {
    # ---------------------------------------------------------- menu utama
    "buy": {
        "id": "🛒 Menu Layanan",
        "en": "🛒 Services",
        "ms": "🛒 Menu Perkhidmatan",
        "zh": "🛒 服务菜单",
    },
    "check": {
        "id": "🔎 Cek Pesanan",
        "en": "🔎 Track Order",
        "ms": "🔎 Semak Pesanan",
        "zh": "🔎 查询订单",
    },
    "catalog": {
        "id": "🛍️ Katalog Produk",
        "en": "🛍️ Product Catalog",
        "ms": "🛍️ Katalog Produk",
        "zh": "🛍️ 产品目录",
    },
    "nokos": {
        "id": "📱 Nokos",
        "en": "📱 Virtual Number",
        "ms": "📱 Nombor Maya",
        "zh": "📱 虚拟号码",
    },
    "fav": {
        "id": "⭐ Favorit",
        "en": "⭐ Favorites",
        "ms": "⭐ Kegemaran",
        "zh": "⭐ 收藏",
    },
    "hist": {
        "id": "🧾 Riwayat",
        "en": "🧾 History",
        "ms": "🧾 Sejarah",
        "zh": "🧾 历史",
    },
    "guide": {
        "id": "Panduan",
        "en": "Guide",
        "ms": "Panduan",
        "zh": "指南",
    },
    "info": {
        "id": "ℹ️ Info Bot",
        "en": "ℹ️ Bot Info",
        "ms": "ℹ️ Info Bot",
        "zh": "ℹ️ 机器人信息",
    },
    "contact": {
        "id": "📞 Hubungi Admin",
        "en": "📞 Contact Admin",
        "ms": "📞 Hubungi Admin",
        "zh": "📞 联系管理员",
    },
    "delchat": {
        "id": "🧹 Hapus Riwayat Chat",
        "en": "🧹 Clear Chat History",
        "ms": "🧹 Padam Sejarah Sembang",
        "zh": "🧹 清除聊天记录",
    },
    "admin": {
        "id": "⚙️ Admin",
        "en": "⚙️ Admin",
        "ms": "⚙️ Admin",
        "zh": "⚙️ 管理员",
    },
    "lang": {
        "id": "🌐 Bahasa",
        "en": "🌐 Language",
        "ms": "🌐 Bahasa",
        "zh": "🌐 语言",
    },
    "balance": {
        "id": "💰 Saldo Saya",
        "en": "💰 My Balance",
        "ms": "💰 Baki Saya",
        "zh": "💰 我的余额",
    },
    "menu_home": {
        "id": "🏠 Menu Utama",
        "en": "🏠 Main Menu",
        "ms": "🏠 Menu Utama",
        "zh": "🏠 主菜单",
    },
    "mini": {
        "id": "🌐 Mini App",
        "en": "🌐 Mini App",
        "ms": "🌐 Mini App",
        "zh": "🌐 迷你应用",
    },
    # ------------------------------------------------------------- bahasa
    "lang_title": {
        "id": "🌐 <b>Pilih Bahasa</b>",
        "en": "🌐 <b>Choose Language</b>",
        "ms": "🌐 <b>Pilih Bahasa</b>",
        "zh": "🌐 <b>选择语言</b>",
    },
    "lang_choose": {
        "id": "Pilih bahasa tampilan bot:",
        "en": "Choose the bot display language:",
        "ms": "Pilih bahasa paparan bot:",
        "zh": "请选择机器人显示语言：",
    },
    "lang_saved": {
        "id": "Bahasa disimpan.",
        "en": "Language saved.",
        "ms": "Bahasa disimpan.",
        "zh": "语言已保存。",
    },
    "lang_note": {
        "id": "Menu, saldo, dan notifikasi memakai bahasa ini.",
        "en": "The menu, balance and notifications use this language.",
        "ms": "Menu, baki dan pemberitahuan menggunakan bahasa ini.",
        "zh": "菜单、余额和通知使用此语言。",
    },
    # -------------------------------------------------------------- saldo
    "bal_title": {
        "id": "💰 <b>Saldo Saya</b>",
        "en": "💰 <b>My Balance</b>",
        "ms": "💰 <b>Baki Saya</b>",
        "zh": "💰 <b>我的余额</b>",
    },
    "bal_amount": {
        "id": "Saldo: <b>{amount}</b>",
        "en": "Balance: <b>{amount}</b>",
        "ms": "Baki: <b>{amount}</b>",
        "zh": "余额：<b>{amount}</b>",
    },
    "bal_history": {
        "id": "Mutasi terakhir:",
        "en": "Latest transactions:",
        "ms": "Mutasi terkini:",
        "zh": "最近交易：",
    },
    "bal_empty": {
        "id": "Belum ada mutasi saldo.",
        "en": "No balance transactions yet.",
        "ms": "Belum ada mutasi baki.",
        "zh": "暂无余额交易。",
    },
    "bal_note": {
        "id": "Saldo ditambahkan oleh admin. Hubungi admin bila saldo belum masuk.",
        "en": "The admin adds the balance. Contact the admin if it is missing.",
        "ms": "Baki ditambah oleh admin. Hubungi admin jika baki belum masuk.",
        "zh": "余额由管理员添加。如未到账，请联系管理员。",
    },
    # ------------------------------------------------------------- deposit
    "dep_btn": {
        "id": "💳 Isi Saldo",
        "en": "💳 Top Up",
        "ms": "💳 Tambah Baki",
        "zh": "💳 充值",
    },
    "dep_title": {
        "id": "💳 Deposit Saldo",
        "en": "💳 Balance Deposit",
        "ms": "💳 Deposit Baki",
        "zh": "💳 余额充值",
    },
    "dep_disabled": {
        "id": "Deposit manual sedang dinonaktifkan admin.",
        "en": "Manual deposit is disabled by the admin.",
        "ms": "Deposit manual dimatikan oleh admin.",
        "zh": "管理员已关闭手动充值。",
    },
    "dep_intro": {
        "id": "Isi saldo dengan transfer manual. Saldo masuk setelah admin memeriksa bukti pembayaran.",
        "en": "Top up by manual transfer. The balance is credited after the admin checks your payment proof.",
        "ms": "Tambah baki melalui pemindahan manual. Baki masuk selepas admin memeriksa bukti pembayaran.",
        "zh": "通过手动转账充值。管理员核对付款凭证后余额到账。",
    },
    "dep_minmax": {
        "id": "Nominal: <b>{min}</b> - <b>{max}</b>",
        "en": "Amount: <b>{min}</b> - <b>{max}</b>",
        "ms": "Jumlah: <b>{min}</b> - <b>{max}</b>",
        "zh": "金额：<b>{min}</b> - <b>{max}</b>",
    },
    "dep_choose": {
        "id": "Pilih nominal deposit:",
        "en": "Choose a deposit amount:",
        "ms": "Pilih jumlah deposit:",
        "zh": "选择充值金额：",
    },
    "dep_custom": {
        "id": "✍️ Nominal Lain",
        "en": "✍️ Other Amount",
        "ms": "✍️ Jumlah Lain",
        "zh": "✍️ 其他金额",
    },
    "dep_custom_prompt": {
        "id": "Kirim nominal deposit (angka saja), contoh: <code>50000</code>.",
        "en": "Send the deposit amount (digits only), for example: <code>50000</code>.",
        "ms": "Hantar jumlah deposit (angka sahaja), contoh: <code>50000</code>.",
        "zh": "请输入充值金额（仅数字），例如：<code>50000</code>。",
    },
    "dep_amount_invalid": {
        "id": "Nominal tidak valid. Masukkan angka antara {min} dan {max}.",
        "en": "Invalid amount. Enter a number between {min} and {max}.",
        "ms": "Jumlah tidak sah. Masukkan angka antara {min} dan {max}.",
        "zh": "金额无效。请输入 {min} 至 {max} 之间的数字。",
    },
    "dep_created": {
        "id": "Deposit <code>{code}</code> dibuat.\nNominal: <b>{amount}</b>\n\n{instructions}\n\nSetelah transfer, kirim bukti pembayaran lewat tombol di bawah.",
        "en": "Deposit <code>{code}</code> created.\nAmount: <b>{amount}</b>\n\n{instructions}\n\nAfter the transfer, send the payment proof with the button below.",
        "ms": "Deposit <code>{code}</code> dibuat.\nJumlah: <b>{amount}</b>\n\n{instructions}\n\nSelepas pemindahan, hantar bukti pembayaran melalui butang di bawah.",
        "zh": "充值 <code>{code}</code> 已创建。\n金额：<b>{amount}</b>\n\n{instructions}\n\n转账后，请通过下方按钮发送付款凭证。",
    },
    "dep_proof_btn": {
        "id": "📤 Kirim Bukti Pembayaran",
        "en": "📤 Send Payment Proof",
        "ms": "📤 Hantar Bukti Pembayaran",
        "zh": "📤 发送付款凭证",
    },
    "dep_proof_prompt": {
        "id": "Kirim <b>FOTO</b> bukti transfer untuk deposit <code>{code}</code>.",
        "en": "Send a <b>PHOTO</b> of the transfer receipt for deposit <code>{code}</code>.",
        "ms": "Hantar <b>FOTO</b> bukti pemindahan untuk deposit <code>{code}</code>.",
        "zh": "请发送充值 <code>{code}</code> 的转账凭证<b>照片</b>。",
    },
    "dep_proof_received": {
        "id": "📨 Bukti diterima. Deposit <code>{code}</code> menunggu persetujuan admin. Saldo belum bertambah.",
        "en": "📨 Proof received. Deposit <code>{code}</code> is waiting for admin approval. The balance is not added yet.",
        "ms": "📨 Bukti diterima. Deposit <code>{code}</code> menunggu persetujuan admin. Baki belum ditambah.",
        "zh": "📨 已收到凭证。充值 <code>{code}</code> 等待管理员审核，余额尚未到账。",
    },
    "dep_pending_note": {
        "id": "Saldo hanya bertambah setelah admin menyetujui deposit.",
        "en": "The balance is credited only after the admin approves the deposit.",
        "ms": "Baki hanya ditambah selepas admin menyetujui deposit.",
        "zh": "仅当管理员批准充值后，余额才会到账。",
    },
    "dep_cancel": {
        "id": "❌ Batalkan Deposit",
        "en": "❌ Cancel Deposit",
        "ms": "❌ Batal Deposit",
        "zh": "❌ 取消充值",
    },
    "dep_canceled": {
        "id": "Deposit dibatalkan.",
        "en": "Deposit canceled.",
        "ms": "Deposit dibatalkan.",
        "zh": "充值已取消。",
    },
    "dep_expired_note": {
        "id": "⌛ Deposit ini sudah kedaluwarsa karena tidak ada bukti pembayaran sampai batas waktu. Silakan buat deposit baru.",
        "en": "⌛ This deposit has expired because no payment proof arrived in time. Please create a new deposit.",
        "ms": "⌛ Deposit ini telah tamat tempoh kerana tiada bukti pembayaran sehingga had masa. Sila buat deposit baharu.",
        "zh": "⌛ 该充值已过期，因为未在期限内发送付款凭证。请重新创建充值。",
    },
    "dep_expired": {
        "id": "⌛ Deposit <code>{code}</code> kedaluwarsa setelah {minutes} menit tanpa bukti pembayaran. Buat deposit baru bila masih ingin mengisi saldo.",
        "en": "⌛ Deposit <code>{code}</code> expired after {minutes} minutes without payment proof. Create a new deposit if you still want to top up.",
        "ms": "⌛ Deposit <code>{code}</code> tamat tempoh selepas {minutes} minit tanpa bukti pembayaran. Buat deposit baharu jika masih mahu menambah baki.",
        "zh": "⌛ 充值 <code>{code}</code> 在 {minutes} 分钟内未收到付款凭证，已过期。如需充值请重新创建。",
    },
    "dep_deadline": {
        "id": "⏱️ Batas waktu: {minutes} menit. Deposit tanpa bukti akan ditutup otomatis.",
        "en": "⏱️ Deadline: {minutes} minutes. Deposits without proof are closed automatically.",
        "ms": "⏱️ Had masa: {minutes} minit. Deposit tanpa bukti ditutup secara automatik.",
        "zh": "⏱️ 期限：{minutes} 分钟。未提交凭证的充值将自动关闭。",
    },
    "dep_open_limit": {
        "id": "⚠️ Kamu masih punya {max} deposit terbuka. Selesaikan atau batalkan dulu sebelum membuat deposit baru.",
        "en": "⚠️ You still have {max} open deposits. Finish or cancel one before creating a new deposit.",
        "ms": "⚠️ Anda masih mempunyai {max} deposit terbuka. Selesaikan atau batalkan dahulu sebelum membuat deposit baharu.",
        "zh": "⚠️ 你还有 {max} 个未完成的充值。请先完成或取消，再创建新的充值。",
    },
    "dep_history": {
        "id": "Riwayat deposit:",
        "en": "Deposit history:",
        "ms": "Sejarah deposit:",
        "zh": "充值记录：",
    },
    "dep_none": {
        "id": "Belum ada deposit.",
        "en": "No deposits yet.",
        "ms": "Belum ada deposit.",
        "zh": "暂无充值记录。",
    },
    "dep_open_btn": {
        "id": "Lihat Tagihan",
        "en": "Open Payment",
        "ms": "Lihat Tagihan",
        "zh": "查看账单",
    },
    "dep_error": {
        "id": "⚠️ Gagal membuat deposit. Coba lagi sebentar atau hubungi admin.",
        "en": "⚠️ Could not create the deposit. Try again shortly or contact the admin.",
        "ms": "⚠️ Gagal membuat deposit. Cuba lagi sebentar atau hubungi admin.",
        "zh": "⚠️ 无法创建充值。请稍后重试或联系管理员。",
    },
    "dep_st_pending": {
        "id": "⏳ Menunggu",
        "en": "⏳ Pending",
        "ms": "⏳ Menunggu",
        "zh": "⏳ 等待中",
    },
    "dep_st_approved": {
        "id": "✅ Disetujui",
        "en": "✅ Approved",
        "ms": "✅ Diluluskan",
        "zh": "✅ 已批准",
    },
    "dep_st_rejected": {
        "id": "❌ Ditolak",
        "en": "❌ Rejected",
        "ms": "❌ Ditolak",
        "zh": "❌ 已拒绝",
    },
    "dep_st_canceled": {
        "id": "🚫 Dibatalkan",
        "en": "🚫 Canceled",
        "ms": "🚫 Dibatalkan",
        "zh": "🚫 已取消",
    },
    "dep_st_expired": {
        "id": "⌛ Kedaluwarsa",
        "en": "⌛ Expired",
        "ms": "⌛ Tamat tempoh",
        "zh": "⌛ 已过期",
    },
    "dep_admin_new": {
        "id": "💳 <b>Deposit Baru</b>\n\nKode: <code>{code}</code>\nPengguna: <b>{name}</b> (<code>{user_id}</code>)\nNominal: <b>{amount}</b>\nStatus: bukti diterima, menunggu persetujuan.",
        "en": "💳 <b>New Deposit</b>\n\nCode: <code>{code}</code>\nUser: <b>{name}</b> (<code>{user_id}</code>)\nAmount: <b>{amount}</b>\nStatus: proof received, awaiting approval.",
        "ms": "💳 <b>Deposit Baharu</b>\n\nKod: <code>{code}</code>\nPengguna: <b>{name}</b> (<code>{user_id}</code>)\nJumlah: <b>{amount}</b>\nStatus: bukti diterima, menunggu kelulusan.",
        "zh": "💳 <b>新充值</b>\n\n编号：<code>{code}</code>\n用户：<b>{name}</b> (<code>{user_id}</code>)\n金额：<b>{amount}</b>\n状态：已收到凭证，等待审核。",
    },
    "dep_user_approved": {
        "id": "✅ Deposit <code>{code}</code> disetujui. Saldo baru: <b>{balance}</b>.",
        "en": "✅ Deposit <code>{code}</code> approved. New balance: <b>{balance}</b>.",
        "ms": "✅ Deposit <code>{code}</code> diluluskan. Baki baharu: <b>{balance}</b>.",
        "zh": "✅ 充值 <code>{code}</code> 已批准。新余额：<b>{balance}</b>。",
    },
    "dep_user_rejected": {
        "id": "❌ Deposit <code>{code}</code> ditolak. Saldo tidak berubah.",
        "en": "❌ Deposit <code>{code}</code> rejected. The balance did not change.",
        "ms": "❌ Deposit <code>{code}</code> ditolak. Baki tidak berubah.",
        "zh": "❌ 充值 <code>{code}</code> 已拒绝。余额未变化。",
    },
    "dep_taken": {
        "id": "Deposit ini sudah diproses sebelumnya.",
        "en": "This deposit was already processed.",
        "ms": "Deposit ini sudah diproses sebelum ini.",
        "zh": "该充值已处理。",
    },
    "dep_intro_auto": {
        "id": "Isi saldo lewat transfer manual atau bayar otomatis QRIS. Saldo masuk setelah admin menyetujui bukti, atau otomatis setelah pembayaran lunas.",
        "en": "Top up by manual transfer or automatic QRIS payment. The balance is credited after the admin approves the proof, or automatically when the payment is paid.",
        "ms": "Tambah baki melalui pemindahan manual atau bayaran QRIS automatik. Baki masuk selepas admin meluluskan bukti, atau secara automatik selepas pembayaran lunas.",
        "zh": "可通过手动转账或 QRIS 自动付款充值。管理员批准凭证后到账，或付款成功后自动到账。",
    },
    "dep_manual_amount": {
        "id": "Nominal: <b>{amount}</b>",
        "en": "Amount: <b>{amount}</b>",
        "ms": "Jumlah: <b>{amount}</b>",
        "zh": "金额：<b>{amount}</b>",
    },
    "dep_total_fee": {
        "id": "Total Bayar: <b>{total}</b> (termasuk biaya)",
        "en": "Total to pay: <b>{total}</b> (including fees)",
        "ms": "Jumlah bayaran: <b>{total}</b> (termasuk caj)",
        "zh": "应付总额：<b>{total}</b>（含手续费）",
    },
    "dep_auto_intro": {
        "id": "Bayar otomatis lewat QRIS gateway. Saldo masuk sendiri setelah pembayaran lunas.",
        "en": "Pay automatically with a gateway QRIS. The balance is added as soon as the payment is paid.",
        "ms": "Bayar secara automatik melalui QRIS gateway. Baki masuk sendiri selepas pembayaran lunas.",
        "zh": "通过网关 QRIS 自动付款。付款成功后余额自动到账。",
    },
    "dep_methods_title": {
        "id": "Pilih metode deposit:",
        "en": "Choose a deposit method:",
        "ms": "Pilih kaedah deposit:",
        "zh": "选择充值方式：",
    },
    "dep_manual_btn": {
        "id": "🏦 Transfer Manual",
        "en": "🏦 Manual Transfer",
        "ms": "🏦 Pemindahan Manual",
        "zh": "🏦 手动转账",
    },
    "dep_auto_off": {
        "id": "⚡ Pembayaran otomatis belum aktif. Admin belum mengatur gateway QRIS. Pakai transfer manual di bawah.",
        "en": "⚡ Automatic payment is not active yet. The admin has not set up a QRIS gateway. Use the manual transfer below.",
        "ms": "⚡ Pembayaran automatik belum aktif. Admin belum menetapkan gerbang QRIS. Guna pemindahan manual di bawah.",
        "zh": "⚡ 自动付款尚未启用。管理员还未设置 QRIS 网关。请使用下方的手动转账。",
    },
    "dep_manual_off": {
        "id": "🏦 Transfer manual belum dibuka admin. Pakai pembayaran otomatis bila tersedia, atau hubungi admin untuk mengaktifkannya.",
        "en": "🏦 Manual transfer is not open yet. Use automatic payment if available, or contact the admin to turn it on.",
        "ms": "🏦 Pemindahan manual belum dibuka oleh admin. Guna pembayaran automatik jika ada, atau hubungi admin untuk mengaktifkannya.",
        "zh": "🏦 手动转账尚未开放。如有自动付款请使用它，或联系管理员开启。",
    },
    "dep_auto_off_btn": {
        "id": "⚡ Otomatis (belum aktif)",
        "en": "⚡ Automatic (not active)",
        "ms": "⚡ Automatik (belum aktif)",
        "zh": "⚡ 自动付款（未启用）",
    },
    "dep_manual_off_btn": {
        "id": "🏦 Manual (belum aktif)",
        "en": "🏦 Manual (not active)",
        "ms": "🏦 Manual (belum aktif)",
        "zh": "🏦 手动转账（未启用）",
    },
    "dep_auto_created": {
        "id": "⚡ <b>{gateway}</b>\n\nKode: <code>{code}</code>\nNominal: <b>{amount}</b>\nBatas: {deadline}\n\nSaldo otomatis bertambah setelah pembayaran lunas.",
        "en": "⚡ <b>{gateway}</b>\n\nCode: <code>{code}</code>\nAmount: <b>{amount}</b>\nDeadline: {deadline}\n\nThe balance is added automatically after the payment is paid.",
        "ms": "⚡ <b>{gateway}</b>\n\nKod: <code>{code}</code>\nJumlah: <b>{amount}</b>\nHad: {deadline}\n\nBaki ditambah secara automatik selepas pembayaran lunas.",
        "zh": "⚡ <b>{gateway}</b>\n\n编号：<code>{code}</code>\n金额：<b>{amount}</b>\n截止：{deadline}\n\n付款成功后余额自动到账。",
    },
    "dep_auto_check": {
        "id": "🔄 Cek Pembayaran",
        "en": "🔄 Check Payment",
        "ms": "🔄 Semak Pembayaran",
        "zh": "🔄 检查付款",
    },
    "dep_auto_paid": {
        "id": "✅ Deposit <code>{code}</code> lunas. Saldo bertambah <b>{amount}</b>. Saldo sekarang <b>{balance}</b>.",
        "en": "✅ Deposit <code>{code}</code> paid. Balance increased by <b>{amount}</b>. Current balance <b>{balance}</b>.",
        "ms": "✅ Deposit <code>{code}</code> lunas. Baki ditambah <b>{amount}</b>. Baki sekarang <b>{balance}</b>.",
        "zh": "✅ 充值 <code>{code}</code> 已付款。余额增加 <b>{amount}</b>。当前余额 <b>{balance}</b>。",
    },
    "dep_auto_wait": {
        "id": "⏳ Pembayaran belum terdeteksi. Tunggu sebentar, lalu cek lagi.",
        "en": "⏳ Payment not detected yet. Wait a moment, then check again.",
        "ms": "⏳ Pembayaran belum dikesan. Tunggu sebentar, kemudian semak semula.",
        "zh": "⏳ 尚未检测到付款。请稍等后再次检查。",
    },
    "dep_auto_expired": {
        "id": "⌛ Tagihan kedaluwarsa. Silakan buat deposit baru.",
        "en": "⌛ The bill expired. Please create a new deposit.",
        "ms": "⌛ Bil telah tamat tempoh. Sila buat deposit baharu.",
        "zh": "⌛ 账单已过期。请重新充值。",
    },
    "dep_auto_failed": {
        "id": "❌ Pembayaran otomatis gagal dibuat: {error}",
        "en": "❌ Automatic payment could not be created: {error}",
        "ms": "❌ Pembayaran automatik gagal dibuat: {error}",
        "zh": "❌ 无法创建自动付款：{error}",
    },
    # -------------------------------------------------- notifikasi stok
    "stock_btn": {
        "id": "🔔 Beri Tahu Saya",
        "en": "🔔 Notify Me",
        "ms": "🔔 Beritahu Saya",
        "zh": "🔔 通知我",
    },
    "stock_ok": {
        "id": "🔔 Kamu akan diberi tahu saat stok tersedia lagi.",
        "en": "🔔 You will be notified when the item is back in stock.",
        "ms": "🔔 Anda akan dimaklumkan apabila stok tersedia semula.",
        "zh": "🔔 补货后我们会通知你。",
    },
    "stock_out": {
        "id": "❌ Stok sedang habis. Tekan tombol di bawah untuk notifikasi.",
        "en": "❌ Out of stock. Press the button below for a notification.",
        "ms": "❌ Stok sedang habis. Tekan butang di bawah untuk pemberitahuan.",
        "zh": "❌ 暂时缺货。点击下方按钮获取通知。",
    },
    "stock_already": {
        "id": "Kamu sudah terdaftar untuk notifikasi stok produk ini.",
        "en": "You are already registered for this stock notification.",
        "ms": "Anda sudah berdaftar untuk pemberitahuan stok ini.",
        "zh": "你已登记此商品的补货通知。",
    },
    "stock_message": {
        "id": "🔔 <b>Stok tersedia lagi</b>\n\n{product}\n{detail}\n\nBuka katalog untuk membeli.",
        "en": "🔔 <b>Back in stock</b>\n\n{product}\n{detail}\n\nOpen the catalog to buy.",
        "ms": "🔔 <b>Stok tersedia semula</b>\n\n{product}\n{detail}\n\nBuka katalog untuk membeli.",
        "zh": "🔔 <b>已补货</b>\n\n{product}\n{detail}\n\n打开目录即可购买。",
    },
}


# ---------------------------------------------------------------- tombol
STRINGS.update({
    "more": {"id": "Lainnya", "en": "More", "ms": "Lain-lain", "zh": "更多"},
    "btn_prev": {
        "id": "⬅️ Sebelumnya",
        "en": "⬅️ Previous",
        "ms": "⬅️ Sebelumnya",
        "zh": "⬅️ 上一页",
    },
    "btn_next": {
        "id": "Berikutnya ➡️",
        "en": "Next ➡️",
        "ms": "Seterusnya ➡️",
        "zh": "下一页 ➡️",
    },
    "btn_search": {
        "id": "🔍 Cari Layanan",
        "en": "🔍 Search Services",
        "ms": "🔍 Cari Perkhidmatan",
        "zh": "🔍 搜索服务",
    },
    "btn_search_again": {
        "id": "🔍 Cari Lagi",
        "en": "🔍 Search Again",
        "ms": "🔍 Cari Lagi",
        "zh": "🔍 再次搜索",
    },
    "btn_menu": {"id": "🏠 Menu", "en": "🏠 Menu", "ms": "🏠 Menu", "zh": "🏠 菜单"},
    "btn_cat": {
        "id": "📂 Kategori",
        "en": "📂 Categories",
        "ms": "📂 Kategori",
        "zh": "📂 分类",
    },
    "btn_back": {"id": "⬅️ Kembali", "en": "⬅️ Back", "ms": "⬅️ Kembali", "zh": "⬅️ 返回"},
    "btn_buy": {
        "id": "🛒 Beli Sekarang",
        "en": "🛒 Buy Now",
        "ms": "🛒 Beli Sekarang",
        "zh": "🛒 立即购买",
    },
    "btn_save_fav": {
        "id": "⭐ Simpan Favorit",
        "en": "⭐ Save Favorite",
        "ms": "⭐ Simpan Kegemaran",
        "zh": "⭐ 收藏",
    },
    "btn_del_fav": {
        "id": "💔 Hapus Favorit",
        "en": "💔 Remove Favorite",
        "ms": "💔 Buang Kegemaran",
        "zh": "💔 取消收藏",
    },
    "btn_all_services": {
        "id": "🗂️ Semua Layanan {label}",
        "en": "🗂️ All {label} Services",
        "ms": "🗂️ Semua Perkhidmatan {label}",
        "zh": "🗂️ 全部 {label} 服务",
    },
    "btn_platform": {
        "id": "⬅️ Platform",
        "en": "⬅️ Platform",
        "ms": "⬅️ Platform",
        "zh": "⬅️ 平台",
    },
    "btn_confirm": {
        "id": "✅ Konfirmasi Pesanan",
        "en": "✅ Confirm Order",
        "ms": "✅ Sahkan Pesanan",
        "zh": "✅ 确认订单",
    },
    "btn_cancel": {
        "id": "❌ Batalkan",
        "en": "❌ Cancel",
        "ms": "❌ Batal",
        "zh": "❌ 取消",
    },
    "btn_close": {"id": "❌ Tutup", "en": "❌ Close", "ms": "❌ Tutup", "zh": "❌ 关闭"},
    "btn_continue": {
        "id": "✅ Lanjut",
        "en": "✅ Continue",
        "ms": "✅ Teruskan",
        "zh": "✅ 继续",
    },
    "btn_pay_auto": {
        "id": "💳 PEMBAYARAN OTOMATIS",
        "en": "💳 AUTOMATIC PAYMENT",
        "ms": "💳 PEMBAYARAN AUTOMATIK",
        "zh": "💳 自动支付",
    },
    "btn_pay_manual": {
        "id": "🧾 PEMBAYARAN MANUAL",
        "en": "🧾 MANUAL PAYMENT",
        "ms": "🧾 PEMBAYARAN MANUAL",
        "zh": "🧾 手动支付",
    },
    "btn_check_order": {
        "id": "🔎 Cek Pesanan",
        "en": "🔎 Track Order",
        "ms": "🔎 Semak Pesanan",
        "zh": "🔎 查询订单",
    },
})

# ---------------------------------------------------------------- layanan
STRINGS.update({
    "svc_cat_title": {
        "id": "📂 <b>Kategori Layanan</b>",
        "en": "📂 <b>Service Categories</b>",
        "ms": "📂 <b>Kategori Perkhidmatan</b>",
        "zh": "📂 <b>服务分类</b>",
    },
    "svc_cat_count": {
        "id": "Tersedia <b>{total}</b> kategori. Pilih kategori untuk melihat layanan.",
        "en": "<b>{total}</b> categories available. Choose one to see services.",
        "ms": "<b>{total}</b> kategori tersedia. Pilih kategori untuk melihat perkhidmatan.",
        "zh": "共有 <b>{total}</b> 个分类。选择分类查看服务。",
    },
    "svc_price_hint": {
        "id": "💡 Harga yang tampil adalah harga jual final (per 1.000).",
        "en": "💡 Prices shown are final selling prices (per 1,000).",
        "ms": "💡 Harga yang dipaparkan ialah harga jual akhir (setiap 1,000).",
        "zh": "💡 显示价格为最终售价（每 1,000）。",
    },
    "svc_platform_hint": {
        "id": "💡 Tombol platform ada di <b>Menu Layanan</b>; layar ini memuat semua kategori.",
        "en": "💡 Platform buttons are in the <b>Services</b> menu; this screen lists all categories.",
        "ms": "💡 Butang platform ada di <b>Menu Perkhidmatan</b>; skrin ini menyenaraikan semua kategori.",
        "zh": "💡 平台按钮在<b>服务菜单</b>中；本页显示全部分类。",
    },
    "svc_no_active": {
        "id": "Belum ada layanan aktif. Admin perlu menambahkan sumber layanan dan melakukan sinkronisasi terlebih dahulu.",
        "en": "No active services yet. The admin must add a service source and sync first.",
        "ms": "Belum ada perkhidmatan aktif. Admin perlu menambah sumber perkhidmatan dan menyegerakkannya dahulu.",
        "zh": "暂无可用服务。管理员需先添加服务来源并同步。",
    },
    "svc_empty_cat": {
        "id": "Tidak ada layanan aktif pada kategori ini saat ini.",
        "en": "No active services in this category right now.",
        "ms": "Tiada perkhidmatan aktif dalam kategori ini sekarang.",
        "zh": "此分类当前没有可用服务。",
    },
    "svc_showing": {
        "id": "Menampilkan {shown} dari {total} layanan.",
        "en": "Showing {shown} of {total} services.",
        "ms": "Memaparkan {shown} daripada {total} perkhidmatan.",
        "zh": "显示 {shown}/{total} 项服务。",
    },
    "svc_pick": {
        "id": "Pilih layanan untuk melihat detail harga & ketentuan.",
        "en": "Choose a service to see prices and terms.",
        "ms": "Pilih perkhidmatan untuk melihat harga & syarat.",
        "zh": "选择服务查看价格与条款。",
    },
    "plat_title": {
        "id": "🛍️ <b>Menu Suntik Sosmed</b>",
        "en": "🛍️ <b>Social Media Services</b>",
        "ms": "🛍️ <b>Menu Perkhidmatan Sosial</b>",
        "zh": "🛍️ <b>社交媒体服务</b>",
    },
    "plat_desc": {
        "id": "Pilih platform. Followers, likes, views, komentar, dan layanan lain ada di dalamnya.",
        "en": "Choose a platform. Followers, likes, views, comments and more are inside.",
        "ms": "Pilih platform. Pengikut, suka, tontonan, komen dan lain-lain ada di dalamnya.",
        "zh": "选择平台。粉丝、点赞、播放量、评论等服务都在里面。",
    },
    "plat_more": {
        "id": "Tekan <b>Lainnya</b> untuk membuka semua kategori.",
        "en": "Press <b>More</b> to open all categories.",
        "ms": "Tekan <b>Lain-lain</b> untuk membuka semua kategori.",
        "zh": "点击<b>更多</b>打开全部分类。",
    },
    "plat_none": {
        "id": "Belum ada layanan {label} aktif.",
        "en": "No active {label} services yet.",
        "ms": "Belum ada perkhidmatan {label} aktif.",
        "zh": "暂无 {label} 服务。",
    },
    "plat_none_hint": {
        "id": "Coba lagi setelah admin melakukan sinkronisasi layanan.",
        "en": "Try again after the admin syncs the services.",
        "ms": "Cuba lagi selepas admin menyegerakkan perkhidmatan.",
        "zh": "请等管理员同步服务后再试。",
    },
    "plat_count": {
        "id": "Tersedia <b>{total}</b> layanan dalam {count} sub-kategori.",
        "en": "<b>{total}</b> services in {count} sub-categories.",
        "ms": "<b>{total}</b> perkhidmatan dalam {count} sub-kategori.",
        "zh": "{count} 个子分类中共有 <b>{total}</b> 项服务。",
    },
    "plat_pick": {
        "id": "Pilih sub-kategori, atau buka semua layanan:",
        "en": "Choose a sub-category, or open all services:",
        "ms": "Pilih sub-kategori, atau buka semua perkhidmatan:",
        "zh": "选择子分类，或打开全部服务：",
    },
    "svc_platform_only": {
        "id": "Hanya layanan <b>{label}</b> yang tampil di sini.",
        "en": "Only <b>{label}</b> services are shown here.",
        "ms": "Hanya perkhidmatan <b>{label}</b> dipaparkan di sini.",
        "zh": "此处只显示 <b>{label}</b> 服务。",
    },
    "svc_platform_all": {
        "id": "{emoji} <b>Semua Layanan {label}</b>",
        "en": "{emoji} <b>All {label} Services</b>",
        "ms": "{emoji} <b>Semua Perkhidmatan {label}</b>",
        "zh": "{emoji} <b>全部 {label} 服务</b>",
    },
    "svc_detail_title": {
        "id": "🛍️ <b>Detail Layanan</b>",
        "en": "🛍️ <b>Service Details</b>",
        "ms": "🛍️ <b>Butiran Perkhidmatan</b>",
        "zh": "🛍️ <b>服务详情</b>",
    },
    "lbl_name": {"id": "Nama", "en": "Name", "ms": "Nama", "zh": "名称"},
    "lbl_service_id": {
        "id": "ID Layanan",
        "en": "Service ID",
        "ms": "ID Perkhidmatan",
        "zh": "服务 ID",
    },
    "lbl_category": {"id": "Kategori", "en": "Category", "ms": "Kategori", "zh": "分类"},
    "lbl_type": {"id": "Tipe", "en": "Type", "ms": "Jenis", "zh": "类型"},
    "lbl_price": {
        "id": "Harga / 1.000",
        "en": "Price / 1,000",
        "ms": "Harga / 1,000",
        "zh": "价格 / 1,000",
    },
    "lbl_min_order": {"id": "Minimal Order", "en": "Minimum Order", "ms": "Pesanan Minimum", "zh": "最低下单"},
    "lbl_max_order": {"id": "Maksimal Order", "en": "Maximum Order", "ms": "Pesanan Maksimum", "zh": "最高下单"},
    "lbl_eta": {
        "id": "Estimasi Pengerjaan",
        "en": "Estimated Time",
        "ms": "Anggaran Masa",
        "zh": "预计完成",
    },
    "lbl_na": {"id": "Tidak tersedia", "en": "Not available", "ms": "Tidak tersedia", "zh": "暂无"},
    "lbl_desc": {"id": "Deskripsi", "en": "Description", "ms": "Penerangan", "zh": "说明"},
    "fav_title": {
        "id": "⭐ <b>Favorit Layanan</b>",
        "en": "⭐ <b>Favorite Services</b>",
        "ms": "⭐ <b>Perkhidmatan Kegemaran</b>",
        "zh": "⭐ <b>收藏的服务</b>",
    },
    "fav_count": {
        "id": "<b>{count}</b> layanan tersimpan. Pilih untuk membuka detail.",
        "en": "<b>{count}</b> saved services. Choose one to open details.",
        "ms": "<b>{count}</b> perkhidmatan disimpan. Pilih untuk membuka butiran.",
        "zh": "已保存 <b>{count}</b> 项服务。选择查看详情。",
    },
    "fav_hint": {
        "id": "💡 Hapus favorit dari halaman detail layanan.",
        "en": "💡 Remove favorites from the service detail page.",
        "ms": "💡 Buang kegemaran dari halaman butiran perkhidmatan.",
        "zh": "💡 可在服务详情页取消收藏。",
    },
    "fav_empty": {
        "id": "Belum ada layanan favorit.",
        "en": "No favorite services yet.",
        "ms": "Belum ada perkhidmatan kegemaran.",
        "zh": "暂无收藏的服务。",
    },
    "fav_empty_hint": {
        "id": "Buka detail layanan, lalu tekan <b>⭐ Simpan Favorit</b>.",
        "en": "Open a service, then press <b>⭐ Save Favorite</b>.",
        "ms": "Buka butiran perkhidmatan, kemudian tekan <b>⭐ Simpan Kegemaran</b>.",
        "zh": "打开服务详情，然后点击<b>⭐ 收藏</b>。",
    },
    "search_title": {
        "id": "🔍 <b>Hasil Pencarian</b>",
        "en": "🔍 <b>Search Results</b>",
        "ms": "🔍 <b>Hasil Carian</b>",
        "zh": "🔍 <b>搜索结果</b>",
    },
    "search_none": {
        "id": "Tidak ada layanan yang cocok dengan <b>{query}</b>.",
        "en": "No services match <b>{query}</b>.",
        "ms": "Tiada perkhidmatan sepadan dengan <b>{query}</b>.",
        "zh": "没有匹配 <b>{query}</b> 的服务。",
    },
    "search_try": {
        "id": "Coba kata kunci lain, misalnya nama platform atau jenis layanan.",
        "en": "Try another keyword, such as a platform or service type.",
        "ms": "Cuba kata kunci lain, contohnya nama platform atau jenis perkhidmatan.",
        "zh": "试试其他关键词，例如平台名或服务类型。",
    },
    "search_kw": {"id": "Kata kunci", "en": "Keyword", "ms": "Kata kunci", "zh": "关键词"},
    "search_found": {
        "id": "Ditemukan {total} layanan. Pilih untuk melihat detail.",
        "en": "{total} services found. Choose one for details.",
        "ms": "{total} perkhidmatan ditemui. Pilih untuk melihat butiran.",
        "zh": "找到 {total} 项服务。选择查看详情。",
    },
    "search_min": {
        "id": "Kata kunci minimal 2 karakter. Coba lagi:",
        "en": "Keyword needs at least 2 characters. Try again:",
        "ms": "Kata kunci perlu sekurang-kurangnya 2 aksara. Cuba lagi:",
        "zh": "关键词至少 2 个字符。请重试：",
    },
    "buy_title": {
        "id": "🛒 <b>Pembelian Layanan</b>",
        "en": "🛒 <b>Buy Service</b>",
        "ms": "🛒 <b>Pembelian Perkhidmatan</b>",
        "zh": "🛒 <b>购买服务</b>",
    },
    "buy_step1": {
        "id": "Langkah 1 dari 3",
        "en": "Step 1 of 3",
        "ms": "Langkah 1 daripada 3",
        "zh": "第 1 步，共 3 步",
    },
    "buy_send": {
        "id": "Kirim <b>link / username target</b>.",
        "en": "Send the <b>target link / username</b>.",
        "ms": "Hantar <b>pautan / nama pengguna sasaran</b>.",
        "zh": "发送<b>目标链接 / 用户名</b>。",
    },
    "qty_title": {
        "id": "🛒 <b>Atur Jumlah</b>",
        "en": "🛒 <b>Set Quantity</b>",
        "ms": "🛒 <b>Tetapkan Jumlah</b>",
        "zh": "🛒 <b>设置数量</b>",
    },
    "qty_step": {
        "id": "Langkah 2 dari 3",
        "en": "Step 2 of 3",
        "ms": "Langkah 2 daripada 3",
        "zh": "第 2 步，共 3 步",
    },
    "qty_press": {
        "id": "Tekan tombol ➖ / ➕, atau kirim angka sendiri.",
        "en": "Press ➖ / ➕, or send a number.",
        "ms": "Tekan butang ➖ / ➕, atau hantar nombor sendiri.",
        "zh": "点击 ➖ / ➕，或直接发送数字。",
    },
    "qty_min_warn": {
        "id": "⚠️ <b>NOMINAL BELUM MEMENUHI BATAS</b>",
        "en": "⚠️ <b>AMOUNT BELOW THE MINIMUM</b>",
        "ms": "⚠️ <b>JUMLAH BELUM MENCAPAI HAD</b>",
        "zh": "⚠️ <b>金额未达到最低要求</b>",
    },
    "qty_min_note": {
        "id": "Minimal transaksi adalah {amount}.\nSilakan tambah jumlah pembelian agar dapat melanjutkan.",
        "en": "The minimum order is {amount}.\nAdd more quantity to continue.",
        "ms": "Pesanan minimum ialah {amount}.\nTambah kuantiti untuk meneruskan.",
        "zh": "最低交易额为 {amount}。\n请增加数量以继续。",
    },
    "sess_end": {
        "id": "Sesi pembelian berakhir. Silakan mulai lagi dari menu.",
        "en": "The purchase session ended. Start again from the menu.",
        "ms": "Sesi pembelian tamat. Sila mula semula dari menu.",
        "zh": "购买会话已结束。请从菜单重新开始。",
    },
    "link_invalid": {
        "id": "❌ Link/username tidak valid.\n\nKirim link lengkap (http/https) atau username tanpa spasi.",
        "en": "❌ Invalid link/username.\n\nSend a full link (http/https) or a username without spaces.",
        "ms": "❌ Pautan/nama pengguna tidak sah.\n\nHantar pautan penuh (http/https) atau nama pengguna tanpa ruang.",
        "zh": "❌ 链接/用户名无效。\n\n请发送完整链接（http/https）或不含空格的用户名。",
    },
    "min_short": {
        "id": "Minimal transaksi {amount}. Tambah jumlah dulu.",
        "en": "Minimum order is {amount}. Add more quantity first.",
        "ms": "Pesanan minimum {amount}. Tambah kuantiti dahulu.",
        "zh": "最低交易额为 {amount}。请先增加数量。",
    },
    "lbl_step": {
        "id": "Langkah tombol",
        "en": "Button step",
        "ms": "Langkah butang",
        "zh": "按钮步长",
    },
    "lbl_target": {"id": "Target", "en": "Target", "ms": "Sasaran", "zh": "目标"},
    "lbl_qty": {"id": "Jumlah", "en": "Quantity", "ms": "Kuantiti", "zh": "数量"},
    "lbl_total": {"id": "Total", "en": "Total", "ms": "Jumlah Bayaran", "zh": "总计"},
    "lbl_min": {"id": "Minimal", "en": "Minimum", "ms": "Minimum", "zh": "最低"},
    "lbl_max": {"id": "Maksimal", "en": "Maximum", "ms": "Maksimum", "zh": "最高"},
    "sum_title": {
        "id": "🧾 <b>Ringkasan Pembelian</b>",
        "en": "🧾 <b>Order Summary</b>",
        "ms": "🧾 <b>Ringkasan Pembelian</b>",
        "zh": "🧾 <b>订单摘要</b>",
    },
    "sum_pay": {"id": "Total Bayar", "en": "Amount to Pay", "ms": "Jumlah Bayar", "zh": "应付总额"},
    "sum_deadline": {
        "id": "Batas pembayaran: {minutes} menit setelah pesanan dikonfirmasi (termasuk kode unik 3 digit).",
        "en": "Payment limit: {minutes} minutes after the order is confirmed (includes the 3-digit unique code).",
        "ms": "Had pembayaran: {minutes} minit selepas pesanan disahkan (termasuk kod unik 3 digit).",
        "zh": "付款期限：订单确认后 {minutes} 分钟（含 3 位唯一码）。",
    },
    "sum_confirm": {
        "id": "Tekan <b>Konfirmasi Pesanan</b> untuk membuat invoice.",
        "en": "Press <b>Confirm Order</b> to create the invoice.",
        "ms": "Tekan <b>Sahkan Pesanan</b> untuk membuat invois.",
        "zh": "点击<b>确认订单</b>生成发票。",
    },
    "pay_choose_title": {
        "id": "💳 <b>Pilih Metode Pembayaran</b>",
        "en": "💳 <b>Choose Payment Method</b>",
        "ms": "💳 <b>Pilih Kaedah Pembayaran</b>",
        "zh": "💳 <b>选择支付方式</b>",
    },
    "pay_invoice": {"id": "Invoice", "en": "Invoice", "ms": "Invois", "zh": "发票"},
    "pay_total_shop": {
        "id": "Total Belanja",
        "en": "Order Total",
        "ms": "Jumlah Belanja",
        "zh": "订单总额",
    },
    "pay_code": {"id": "Kode Unik", "en": "Unique Code", "ms": "Kod Unik", "zh": "唯一码"},
    "pay_amount": {"id": "Nominal Bayar", "en": "Amount to Pay", "ms": "Jumlah Bayar", "zh": "应付金额"},
    "pay_transfer_amount": {
        "id": "Nominal Transfer",
        "en": "Transfer Amount",
        "ms": "Jumlah Pindahan",
        "zh": "转账金额",
    },
    "pay_deadline": {
        "id": "Batas Bayar",
        "en": "Pay Before",
        "ms": "Had Bayar",
        "zh": "付款截止",
    },
    "pay_auto_title": {
        "id": "💳 <b>Pembayaran Otomatis</b>",
        "en": "💳 <b>Automatic Payment</b>",
        "ms": "💳 <b>Pembayaran Automatik</b>",
        "zh": "💳 <b>自动支付</b>",
    },
    "pay_auto_note": {
        "id": "QRIS atau kanal lain. Detail pembayaran dikirim di chat ini dan dicek sistem.",
        "en": "QRIS or other channels. Payment details are sent here and checked by the system.",
        "ms": "QRIS atau saluran lain. Butiran pembayaran dihantar di sini dan diperiksa sistem.",
        "zh": "QRIS 或其他渠道。付款信息会发到这里，由系统核对。",
    },
    "pay_manual_title": {
        "id": "🧾 <b>Pembayaran Manual</b>",
        "en": "🧾 <b>Manual Payment</b>",
        "ms": "🧾 <b>Pembayaran Manual</b>",
        "zh": "🧾 <b>手动支付</b>",
    },
    "pay_manual_note": {
        "id": "Transfer bank atau QRIS. Admin memeriksa bukti pembayaran.",
        "en": "Bank transfer or QRIS. The admin checks your payment proof.",
        "ms": "Pindahan bank atau QRIS. Admin memeriksa bukti pembayaran.",
        "zh": "银行转账或 QRIS。管理员会核对付款凭证。",
    },
    "pay_pick": {
        "id": "Pilih salah satu tombol di bawah.",
        "en": "Choose one button below.",
        "ms": "Pilih satu butang di bawah.",
        "zh": "请选择下方按钮。",
    },
    "pay_manual_after": {
        "id": "Setelah membayar manual, kirim foto bukti pembayaran ke bot ini.",
        "en": "After paying manually, send a photo of the payment proof to this bot.",
        "ms": "Selepas bayar secara manual, hantar foto bukti pembayaran ke bot ini.",
        "zh": "手动付款后，请把付款凭证照片发到本机器人。",
    },
    "pay_none": {
        "id": "Belum ada metode pembayaran aktif. Tekan <b>📞 Hubungi Admin</b> agar admin mengirim detail pembayaran langsung.",
        "en": "No active payment method. Press <b>📞 Contact Admin</b> so the admin sends payment details.",
        "ms": "Belum ada kaedah pembayaran aktif. Tekan <b>📞 Hubungi Admin</b> supaya admin menghantar butiran pembayaran.",
        "zh": "暂无可用支付方式。请点击<b>📞 联系管理员</b>获取付款信息。",
    },
    "saldo_not_enough": {
        "id": "Saldo tidak cukup. Saldo: {balance}, total: {total}.",
        "en": "Balance is not enough. Balance: {balance}, total: {total}.",
        "ms": "Baki tidak mencukupi. Baki: {balance}, jumlah: {total}.",
        "zh": "余额不足。余额：{balance}，应付：{total}。",
    },
    "saldo_paid": {
        "id": "💰 <b>Pembayaran dengan Saldo</b>\n\nInvoice: <code>{invoice}</code>\nTotal: <b>{total}</b>\nSisa saldo: <b>{balance}</b>\n\nPesanan sedang diproses.",
        "en": "💰 <b>Paid with Balance</b>\n\nInvoice: <code>{invoice}</code>\nTotal: <b>{total}</b>\nRemaining balance: <b>{balance}</b>\n\nThe order is being processed.",
        "ms": "💰 <b>Dibayar dengan Baki</b>\n\nInvois: <code>{invoice}</code>\nJumlah: <b>{total}</b>\nBaki tinggal: <b>{balance}</b>\n\nPesanan sedang diproses.",
        "zh": "💰 <b>已用余额支付</b>\n\n发票：<code>{invoice}</code>\n总额：<b>{total}</b>\n剩余余额：<b>{balance}</b>\n\n订单正在处理中。",
    },
    "saldo_ok": {
        "id": "Saldo dipakai. Pesanan sedang diproses.",
        "en": "Balance used. The order is being processed.",
        "ms": "Baki digunakan. Pesanan sedang diproses.",
        "zh": "已使用余额。订单正在处理。",
    },
    "pay_saldo_note": {
        "id": "Saldo kamu cukup untuk pesanan ini. Saldo langsung dipotong setelah kamu menekan tombol.",
        "en": "Your balance is enough for this order. It is deducted as soon as you press the button.",
        "ms": "Baki anda mencukupi untuk pesanan ini. Baki dipotong sebaik anda menekan butang.",
        "zh": "余额足够支付此订单。点击按钮后立即扣款。",
    },
    "pay_saldo_btn": {
        "id": "💰 Bayar dengan Saldo ({amount})",
        "en": "💰 Pay with Balance ({amount})",
        "ms": "💰 Bayar dengan Baki ({amount})",
        "zh": "💰 用余额支付（{amount}）",
    },
    "lbl_progress": {"id": "Progress", "en": "Progress", "ms": "Kemajuan", "zh": "进度"},
    "lbl_date": {"id": "Tanggal Transaksi", "en": "Order Date", "ms": "Tarikh Transaksi", "zh": "交易日期"},
    "lbl_pay_status": {
        "id": "Status Pembayaran",
        "en": "Payment Status",
        "ms": "Status Pembayaran",
        "zh": "付款状态",
    },
    "lbl_paid_at": {"id": "Dibayar Pada", "en": "Paid At", "ms": "Dibayar Pada", "zh": "付款时间"},
    "ord_title": {
        "id": "🔄 <b>Status Pesanan</b>",
        "en": "🔄 <b>Order Status</b>",
        "ms": "🔄 <b>Status Pesanan</b>",
        "zh": "🔄 <b>订单状态</b>",
    },
    "btn_show_proof": {
        "id": "tekan tombol di bawah untuk bukti transfer.",
        "en": "press the button below for the payment proof.",
        "ms": "tekan butang di bawah untuk bukti pembayaran.",
        "zh": "点击下方按钮查看付款凭证。",
    },
    "ord_resend": {
        "id": "📤 Kamu bisa mengirim ulang bukti memakai invoice yang sama.",
        "en": "📤 You can resend the proof on the same invoice.",
        "ms": "📤 Anda boleh menghantar semula bukti pada invois yang sama.",
        "zh": "📤 你可以在同一发票上重新提交凭证。",
    },
    "hist_empty": {
        "id": "Belum ada transaksi. Yuk mulai pesanan pertamamu melalui menu Beli Layanan.",
        "en": "No transactions yet. Start your first order in the Buy Service menu.",
        "ms": "Belum ada transaksi. Mulakan pesanan pertama anda melalui menu Beli Perkhidmatan.",
        "zh": "暂无交易。请从购买服务菜单开始你的第一笔订单。",
    },
    "hist_count": {
        "id": "Total transaksi: <b>{total}</b>",
        "en": "Total transactions: <b>{total}</b>",
        "ms": "Jumlah transaksi: <b>{total}</b>",
        "zh": "交易总数：<b>{total}</b>",
    },
    "hist_paid": {
        "id": "Total pembayaran terverifikasi: <b>{amount}</b>",
        "en": "Total verified payments: <b>{amount}</b>",
        "ms": "Jumlah pembayaran disahkan: <b>{amount}</b>",
        "zh": "已验证付款总额：<b>{amount}</b>",
    },
    "hist_pick": {
        "id": "Pilih invoice untuk melihat detail lengkap.",
        "en": "Choose an invoice to see full details.",
        "ms": "Pilih invois untuk melihat butiran penuh.",
        "zh": "选择发票查看完整详情。",
    },
    "history_title": {
        "id": "🧾 <b>Riwayat Transaksi</b>",
        "en": "🧾 <b>Transaction History</b>",
        "ms": "🧾 <b>Sejarah Transaksi</b>",
        "zh": "🧾 <b>交易历史</b>",
    },
})

STRINGS.update({
    "skp_search": {
        "id": "🔎 Cari Produk",
        "en": "🔎 Search Products",
        "ms": "🔎 Cari Produk",
        "zh": "🔎 搜索产品",
    },
    "skp_search_short": {"id": "🔎 Cari", "en": "🔎 Search", "ms": "🔎 Cari", "zh": "🔎 搜索"},
    "skp_hist": {
        "id": "🧾 Pesanan Saya",
        "en": "🧾 My Orders",
        "ms": "🧾 Pesanan Saya",
        "zh": "🧾 我的订单",
    },
    "skp_home_title": {
        "id": "🛍️ <b>Katalog Produk</b>",
        "en": "🛍️ <b>Product Catalog</b>",
        "ms": "🛍️ <b>Katalog Produk</b>",
        "zh": "🛍️ <b>产品目录</b>",
    },
    "skp_pick_cat": {
        "id": "Silakan pilih kategori produk:",
        "en": "Please choose a product category:",
        "ms": "Sila pilih kategori produk:",
        "zh": "请选择产品分类：",
    },
    "skp_pick_product": {
        "id": "Pilih produk ({total} produk):",
        "en": "Choose a product ({total} products):",
        "ms": "Pilih produk ({total} produk):",
        "zh": "选择产品（共 {total} 个）：",
    },
    "skp_pick_variant": {
        "id": "Pilih nominal/varian:",
        "en": "Choose an amount/variant:",
        "ms": "Pilih nominal/varian:",
        "zh": "选择面额/规格：",
    },
    "skp_inactive": {
        "id": "Katalog SekaliPay belum aktif. Admin harus mengisi API key reseller di Menu Admin → SekaliPay Reseller.",
        "en": "The SekaliPay catalog is not active. The admin must fill the reseller API key in Admin Menu → SekaliPay Reseller.",
        "ms": "Katalog SekaliPay belum aktif. Admin perlu mengisi kunci API reseller di Menu Admin → SekaliPay Reseller.",
        "zh": "SekaliPay 目录未启用。管理员需在管理菜单 → SekaliPay Reseller 填写经销商 API 密钥。",
    },
    "skp_empty": {
        "id": "Belum ada produk. Admin perlu menekan Sinkronkan Katalog di Menu Admin → SekaliPay Reseller.",
        "en": "No products yet. The admin must press Sync Catalog in Admin Menu → SekaliPay Reseller.",
        "ms": "Belum ada produk. Admin perlu menekan Segerak Katalog di Menu Admin → SekaliPay Reseller.",
        "zh": "暂无产品。管理员需在管理菜单 → SekaliPay Reseller 点击同步目录。",
    },
    "lbl_process": {"id": "Proses", "en": "Process", "ms": "Proses", "zh": "处理方式"},
    "lbl_stock": {"id": "Stok", "en": "Stock", "ms": "Stok", "zh": "库存"},
    "lbl_fields": {
        "id": "Data yang dibutuhkan:",
        "en": "Required data:",
        "ms": "Data yang diperlukan:",
        "zh": "需要填写：",
    },
    "skp_check_note": {
        "id": "🔍 Produk ini mendukung Cek ID.",
        "en": "🔍 This product supports ID Check.",
        "ms": "🔍 Produk ini menyokong Semak ID.",
        "zh": "🔍 此产品支持 ID 检测。",
    },
})

# Label status Indonesia -> terjemahan. Dipakai untuk status pesanan dan
# pembayaran tanpa mengubah services/orders.py.
LABELS = {
    "Selesai": {"en": "Completed", "ms": "Selesai", "zh": "已完成"},
    "Sebagian": {"en": "Partial", "ms": "Sebahagian", "zh": "部分完成"},
    "Diproses": {"en": "Processing", "ms": "Diproses", "zh": "处理中"},
    "Tertunda": {"en": "Pending", "ms": "Tertunda", "zh": "等待中"},
    "Menunggu Pembayaran": {"en": "Awaiting Payment", "ms": "Menunggu Pembayaran", "zh": "等待付款"},
    "Menunggu Verifikasi": {"en": "Awaiting Verification", "ms": "Menunggu Pengesahan", "zh": "等待审核"},
    "Ditolak": {"en": "Rejected", "ms": "Ditolak", "zh": "已拒绝"},
    "Dibatalkan": {"en": "Canceled", "ms": "Dibatalkan", "zh": "已取消"},
    "Gagal": {"en": "Failed", "ms": "Gagal", "zh": "失败"},
    "Gagal Dikirim": {"en": "Submit Failed", "ms": "Gagal Dihantar", "zh": "提交失败"},
    "Kedaluwarsa": {"en": "Expired", "ms": "Tamat Tempoh", "zh": "已过期"},
    "Lunas": {"en": "Paid", "ms": "Lunas", "zh": "已付款"},
    "Menunggu Bukti": {"en": "Awaiting Proof", "ms": "Menunggu Bukti", "zh": "等待凭证"},
    "Diterima": {"en": "Received", "ms": "Diterima", "zh": "已收到"},
    "Antrean": {"en": "Queued", "ms": "Dalam Baris", "zh": "排队中"},
    "Sedang Diproses": {"en": "In Progress", "ms": "Sedang Diproses", "zh": "进行中"},
}

# Frase progress dari services/orders.order_progress().
PROGRESS = {
    "❌ Kedaluwarsa": {"en": "❌ Expired", "ms": "❌ Tamat Tempoh", "zh": "❌ 已过期"},
    "⚠️ Manual review admin": {"en": "⚠️ Admin review", "ms": "⚠️ Semakan admin", "zh": "⚠️ 管理员审核"},
    "🔁 Menunggu pengiriman ulang bukti": {"en": "🔁 Waiting for a new proof", "ms": "🔁 Menunggu bukti baharu", "zh": "🔁 等待重新提交凭证"},
    "❌ Pembayaran ditolak": {"en": "❌ Payment rejected", "ms": "❌ Pembayaran ditolak", "zh": "❌ 付款被拒绝"},
    "⛔ Dibatalkan": {"en": "⛔ Canceled", "ms": "⛔ Dibatalkan", "zh": "⛔ 已取消"},
    "❌ Gagal": {"en": "❌ Failed", "ms": "❌ Gagal", "zh": "❌ 失败"},
    "⚠️ Gagal dikirim": {"en": "⚠️ Submit failed", "ms": "⚠️ Gagal dihantar", "zh": "⚠️ 提交失败"},
}


# Tahap bar progress dari services/orders.order_progress().
STEPS = {
    "Pembayaran": {"en": "Payment", "ms": "Pembayaran", "zh": "付款"},
    "Verifikasi": {"en": "Verification", "ms": "Pengesahan", "zh": "审核"},
    "Dikirim": {"en": "Submitted", "ms": "Dihantar", "zh": "已提交"},
    "Diproses": {"en": "Processing", "ms": "Diproses", "zh": "处理中"},
    "Selesai sebagian": {"en": "Partially done", "ms": "Selesai sebahagian", "zh": "部分完成"},
    "Selesai": {"en": "Completed", "ms": "Selesai", "zh": "已完成"},
}


def label(lang: object, text: object) -> str:
    """Terjemahkan label status Indonesia; teks lain dikembalikan apa adanya."""

    raw = str(text or "")
    code = normalize(lang)
    if code == DEFAULT_LANG:
        return raw
    table = LABELS.get(raw) or PROGRESS.get(raw)
    if table:
        return table.get(code, raw)
    out = raw
    for word in sorted(STEPS, key=len, reverse=True):
        out = out.replace(word, STEPS[word].get(code, word))
    return out


def normalize(code: object) -> str:
    """Kembalikan kode bahasa yang dikenal; selain itu bahasa bawaan."""

    value = str(code or "").strip().lower()
    return value if value in LANGS else DEFAULT_LANG


def t(lang: object, key: str, **values: object) -> str:
    """Teks satu kunci dalam bahasa ``lang`` (cadangan: bahasa bawaan)."""

    table = STRINGS.get(key) or {}
    text = table.get(normalize(lang)) or table.get(DEFAULT_LANG) or key
    try:
        return text.format(**values)
    except (KeyError, IndexError):
        return text
