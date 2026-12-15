flowchart TB
    subgraph UI["GUI 畫面與主題層"]
        Theme["ui/theme.py\nLIGHT / DARK PALETTE\napply_theme / current_theme\ntheme_changed_signal"]
        ChatView["ui/chat_view.py\nChatView / IpConnectDialog\n• send_message_requested\n• connect_peer_requested\n• open_settings_requested\n• leave_room_requested\n• theme_toggle_requested"]
        Settings["ui/settings_dialog.py\nSettingsDialog\n暱稱 / 頭像設定"]
    end

    subgraph Bridge["橋接與本地設定層"]
        GuiBridge["gui_bridge.py\nGuiBridge\n• 載入/儲存本地設定\n• 解析對等節點頭像\n• 切換/廣播深淺色主題"]
        Store[("user_settings_{port}.json\ndisplay_name / avatar_path / theme")]
    end

    subgraph Core["core 公開介面（QThread）"]
        Config["core.models.SessionConfig\nmode / room_id / port\nnickname / initial_target_ip"]
        Worker["core.chat_worker.ChatWorker\n方法：\n• start_session(config)\n• send_text_message(text)\n• connect_peer(endpoint_str)\n• update_nickname(new_name)\n• leave_room()\n\n訊號：\n• session_started\n• message_received\n• system_notice\n• error_occurred\n• room_left"]
        Item["core.models.ChatItem\nmsg_type / sender_id / sender_name\ntext / timestamp / is_self"]
    end

    Theme -. "即時同步樣式" .-> ChatView
    Theme -. "即時同步樣式" .-> Settings

    GuiBridge <--> Store
    GuiBridge -->|"start_session(config)"| Worker
    Config -. "啟動參數" .-> Worker

    ChatView -->|"send_message_requested"| Worker
    ChatView -->|"connect_peer_requested"| Worker
    ChatView -->|"leave_room_requested"| Worker
    ChatView -->|"open_settings_requested"| GuiBridge
    ChatView -->|"theme_toggle_requested"| GuiBridge

    GuiBridge -->|"開啟對話框"| Settings
    GuiBridge -->|"update_nickname(new_name)"| Worker

    Worker -->|"session_started(id, room, port)"| GuiBridge
    Worker -->|"message_received(ChatItem)"| GuiBridge
    Item -. "訊息資料" .-> Worker
    Worker -->|"system_notice(str)"| ChatView
    Worker -->|"error_occurred(str)"| ChatView
    Worker -->|"room_left()"| GuiBridge


