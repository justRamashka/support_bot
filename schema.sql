USE support_pcklub_bot;

-- 1. Користувачі
CREATE TABLE IF NOT EXISTS users (
    tg_id BIGINT PRIMARY KEY,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    lang ENUM('sk', 'en') NOT NULL DEFAULT 'en',
    first_name VARCHAR(50) NULL,
    last_name VARCHAR(50) NULL,
    registered_at DATETIME NULL,
    ban_until DATETIME NULL,
    ban_reason VARCHAR(255) NULL,
    unreachable_at DATETIME NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2. Тікети підтримки
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id BIGINT NOT NULL,
    topic_id BIGINT NULL,
    support_assignee_nickname BIGINT NULL,
    state ENUM('new', 'open', 'waiting_for_user', 'resolved', 'archived') NOT NULL DEFAULT 'new',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_state_modification DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    card_message_id BIGINT NULL,
    alert_message_id BIGINT NULL,
    last_autoreply_at DATETIME NULL,
    active_key BIGINT GENERATED ALWAYS AS (
        IF(state IN ('new', 'open', 'waiting_for_user'), user_id, NULL)
    ) STORED UNIQUE,

    CONSTRAINT fk_tickets_user
        FOREIGN KEY (user_id) REFERENCES users(tg_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 3. Повідомлення
CREATE TABLE IF NOT EXISTS messages (
    message_id INT AUTO_INCREMENT PRIMARY KEY,
    ticket_id INT NOT NULL,
    user_id BIGINT NOT NULL,
    direction ENUM('to_user', 'to_support') NOT NULL,
    message_type ENUM('pcklub_bot', 'other_bots', 'system') NOT NULL DEFAULT 'pcklub_bot',
    content_type ENUM(
        'text', 'photo', 'document', 'voice', 'video', 'video_note',
        'audio', 'sticker', 'animation', 'location', 'venue', 'contact', 'other'
    ) NOT NULL DEFAULT 'text',
    text TEXT NULL,
    status ENUM('pending', 'delivered', 'seen', 'answered') NOT NULL DEFAULT 'pending',
    user_chat_msg_id BIGINT NULL,
    topic_msg_id BIGINT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    edited_at DATETIME NULL,
    deleted_at DATETIME NULL,

    INDEX idx_messages_ticket_id (ticket_id),
    INDEX idx_messages_user_chat_msg (user_chat_msg_id),
    INDEX idx_messages_topic_msg (topic_msg_id),

    CONSTRAINT fk_messages_ticket
        FOREIGN KEY (ticket_id) REFERENCES tickets(ticket_id)
        ON UPDATE RESTRICT ON DELETE CASCADE,
    CONSTRAINT fk_messages_user
        FOREIGN KEY (user_id) REFERENCES users(tg_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 4. Вкладення (Telegram file_id)
CREATE TABLE IF NOT EXISTS attachments (
    attachment_id INT AUTO_INCREMENT PRIMARY KEY,
    message_id INT NOT NULL,
    file_id VARCHAR(255) NOT NULL,
    file_unique_id VARCHAR(64) NOT NULL,
    file_name VARCHAR(255) NULL,
    mime_type VARCHAR(100) NULL,
    file_size INT NULL,

    INDEX idx_attachments_message_id (message_id),
    INDEX idx_attachments_file_unique_id (file_unique_id),

    CONSTRAINT fk_attachments_message
        FOREIGN KEY (message_id) REFERENCES messages(message_id)
        ON UPDATE RESTRICT ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 5. Журнал аудиту (append-only)
CREATE TABLE IF NOT EXISTS logs (
    log_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    level ENUM('info', 'warning', 'error') NOT NULL DEFAULT 'info',
    actor_type ENUM('user', 'support', 'system') NOT NULL,
    actor_tg_id BIGINT NULL,
    action VARCHAR(50) NOT NULL,
    ticket_id INT NULL,
    message_id INT NULL,
    target_user_id BIGINT NULL,
    details JSON NULL,

    INDEX idx_logs_ticket_created (ticket_id, created_at),
    INDEX idx_logs_target_user_created (target_user_id, created_at),
    INDEX idx_logs_action_created (action, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 6. Тимчасові гілки перегляду архівних тікетів (/history)
CREATE TABLE IF NOT EXISTS ticket_history_previews (
    preview_id INT AUTO_INCREMENT PRIMARY KEY,
    ticket_id INT NOT NULL,
    topic_id BIGINT NOT NULL,
    created_by BIGINT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at DATETIME NOT NULL,

    INDEX idx_history_previews_expires (expires_at),
    INDEX idx_history_previews_ticket (ticket_id),

    CONSTRAINT fk_history_previews_ticket
        FOREIGN KEY (ticket_id) REFERENCES tickets(ticket_id)
        ON UPDATE RESTRICT ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
