import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from telegram_channel_watcher import (
    CHANNEL_SOURCES,
    ChannelPost,
    ChannelSource,
    TelegramChannelWatcher,
    error_price_signal,
    hype_error_signals,
    classify_product,
    is_relevant_deal,
    matching_keywords,
    voucher_alert_kind,
    voucher_discount_percent,
    voucher_filter_self_test,
    parse_channel_posts,
    parse_preview_image,
)


class TelegramChannelWatcherTests(unittest.TestCase):
    def test_context_aware_error_price_filter_avoids_false_positives(self):
        cases = (
            ("Mã đã dùng 90%", "none"),
            ("Voucher đã sử dụng 95%", "none"),
            ("Giảm 50%", "deal"),
            ("Giảm 50%, mã đã dùng 90%", "deal"),
            ("Giảm 70%", "error"),
            ("Tiết kiệm 500.000đ", "error"),
            ("Giảm 35%, tiết kiệm 200.000đ", "error"),
            ("Giảm 35%, tiết kiệm 199.000đ", "deal"),
            ("Giảm 50%, tiết kiệm 199.000đ", "deal"),
            ("Bài tổng hợp nhiều mã:\\nMã VIP giảm 25% tối đa 200K\\nMã MXH giảm 50% tối đa 50K", "deal"),
            ("Mã VIP giảm 25% tối đa 200K, mã MXH giảm 50% tối đa 50K", "deal"),
            ("Đã sử dụng 80% voucher", "none"),
            ("Đã dùng 90%, giảm 30%", "none"),
            ("Kèo quỷ tai nghe Anker", "error"),
            ("Giá đáy lịch sử của SSD", "error"),
            ("Có phải lỗi giá không?", "none"),
            ("Không phải lỗi giá, chỉ là giá sale", "none"),
            ("Sạc giảm 35%", "deal"),
            ("Sạc giảm tối đa 500.000đ", "error"),
            ("Tai nghe giá sản phẩm 500K", "none"),
        )
        for sample, expected in cases:
            with self.subTest(sample=sample):
                self.assertEqual(error_price_signal(sample)[0], expected)

    def test_usage_percentage_does_not_hide_real_discount_in_same_post(self):
        self.assertEqual(voucher_discount_percent("Giảm 50%, mã đã dùng 90%"), 50)
        self.assertEqual(voucher_discount_percent("Mã đã dùng 90%"), None)
        self.assertEqual(hype_error_signals("Kèo quỷ, giá đáy lịch sử"), ("keo quy", "day lich su", "gia day"))

    def test_parse_public_widget_post_text_link_and_photo(self):
        html = """
        <div class="tgme_widget_message_wrap">
          <div class="tgme_widget_message js-widget_message"
               data-post="cuongtruewireless/51045">
            <img class="tgme_widget_message_user_photo"
                 src="https://cdn.example/channel-avatar.jpg">
            <a class="tgme_widget_message_photo_wrap"
               style="background-image:url('https://cdn.example/photo.jpg')"></a>
            <div class="tgme_widget_message_text js-message_text">
              <b>⚠️ Lỗi giá</b><br/>Tai nghe thử nghiệm
              <a href="https://s.lazada.vn/example">Mua ngay</a>
            </div>
          </div>
        </div>
        """
        posts = parse_channel_posts(html)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0].post_id, 51045)
        self.assertIn("Lỗi giá", posts[0].text)
        self.assertIn("Tai nghe thử nghiệm", posts[0].text)
        self.assertEqual(posts[0].photo_url, "https://cdn.example/photo.jpg")
        self.assertIn("https://s.lazada.vn/example", posts[0].links)
        self.assertEqual(posts[0].url, "https://t.me/cuongtruewireless/51045")

    def test_high_comment_count_promotes_only_relevant_product_posts_to_error_group(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(
                Path(folder) / "state.json",
                channels=(CHANNEL_SOURCES[0],),
            )
            hot_post = ChannelPost(
                990, "Tai nghe Anker sale 499K",
                channel_username="cuongtruewireless",
                comment_count=55,
            )
            ordinary_viral_post = ChannelPost(
                991, "Chúc mừng sinh nhật mọi người",
                channel_username="cuongtruewireless",
                comment_count=120,
            )
            warm_post = ChannelPost(
                992, "Tai nghe Anker sale 499K",
                channel_username="cuongtruewireless",
                comment_count=25,
            )
            self.assertEqual(watcher._source_match(hot_post, CHANNEL_SOURCES[0])[0], "error")
            self.assertIsNone(watcher._source_match(ordinary_viral_post, CHANNEL_SOURCES[0]))
            self.assertEqual(watcher._source_match(warm_post, CHANNEL_SOURCES[0])[0], "deal")

    def test_image_led_deals_are_alerted_even_without_discount_or_product_text(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(
                Path(folder) / "state.json",
                channels=(CHANNEL_SOURCES[0],),
            )
            image_post = ChannelPost(
                993, "Check mẫu mới nha",
                photo_url="https://cdn.example/deal-image.jpg",
                channel_username="cuongtruewireless",
            )
            text_only_post = ChannelPost(
                994, "Chúc mừng sinh nhật mọi người",
                channel_username="cuongtruewireless",
            )
            self.assertEqual(
                watcher._source_match(image_post, CHANNEL_SOURCES[0]),
                ("deal", ()),
            )
            self.assertIsNone(watcher._source_match(text_only_post, CHANNEL_SOURCES[0]))

    def test_parser_reads_linked_discussion_comment_count(self):
        html = """
        <div class="tgme_widget_message" data-post="ankervn/989">
          <div class="tgme_widget_message_text">Tai nghe Anker sale 499K</div>
          <a class="tgme_widget_message_comments" href="https://t.me/c/123/45">
            <span class="tgme_widget_message_comments_count">57</span>
            comments
          </a>
        </div>
        """
        post = parse_channel_posts(html, "ankervn")[0]
        self.assertEqual(post.comment_count, 57)

    def test_parser_ignores_channel_avatar_when_post_has_no_media(self):
        html = """
        <div class="tgme_widget_message" data-post="ankervn/988">
          <div class="tgme_widget_message_user">
            <img class="tgme_widget_message_user_photo"
                 src="https://cdn.example/channel-avatar.jpg">
          </div>
          <div class="tgme_widget_message_text">Sạc Anker sale 199.000đ</div>
        </div>
        """
        post = parse_channel_posts(html, "ankervn")[0]
        self.assertEqual(post.photo_url, "")

    def test_parser_reads_img_srcset_and_media_button_links(self):
        html = """
        <div class="tgme_widget_message" data-post="ankervn/987">
          <img class="tgme_widget_message_photo" srcset="https://cdn.example/large.jpg 2x">
          <a class="tgme_widget_message_inline_button" href="https://s.shopee.vn/deal">Mua ngay</a>
          <div class="tgme_widget_message_text">Sạc Anker sale 199.000đ</div>
        </div>
        """
        post = parse_channel_posts(html, "ankervn")[0]
        self.assertEqual(post.photo_url, "https://cdn.example/large.jpg")
        self.assertIn("https://s.shopee.vn/deal", post.links)

    def test_product_category_detection_uses_vietnamese_keywords(self):
        self.assertEqual(classify_product("Tai nghe Bluetooth không dây"), "Tai nghe")
        self.assertEqual(classify_product("Điện thoại iPhone 16"), "Điện thoại")
        self.assertEqual(classify_product("Máy hút bụi mini"), "Gia dụng điện tử")
        self.assertEqual(classify_product("Một món hàng không rõ"), "Khác")
        self.assertEqual(classify_product("Loại hàng này chưa rõ"), "Khác")
        self.assertEqual(classify_product("Loa Bluetooth mini"), "Loa & âm thanh")

    def test_open_graph_product_image_parser(self):
        html = '''
        <html><head>
          <meta property="og:title" content="Tai nghe không dây">
          <meta property="og:image" content="//cdn.example/item.jpg">
        </head></html>
        '''
        self.assertEqual(
            parse_preview_image(html, "https://www.lazada.vn/products/item"),
            "https://cdn.example/item.jpg",
        )

    def test_relay_sends_source_image_and_original_text_without_buttons(self):
        post = ChannelPost(51047, "Lỗi giá tai nghe Bluetooth\\nMô tả đầy đủ.", "https://cdn.example/post.jpg", ["https://www.lazada.vn/products/earbuds"])
        with patch("telegram_channel_watcher.send_photo") as send_image, patch("telegram_channel_watcher.send_message") as send_text:
            result = TelegramChannelWatcher._relay_post(post, "token", "123")
        self.assertTrue(result)
        send_image.assert_called_once()
        caption = send_image.call_args.args[3]
        self.assertTrue(caption.rstrip().endswith("💥"))
        self.assertIn("<b>Lỗi giá</b>", caption)
        self.assertIn("<b>Lỗi giá</b> tai nghe Bluetooth", caption)
        self.assertIn("https://t.me/cuongtruewireless/51047", caption)
        send_text.assert_not_called()
        self.assertNotIn("MUA NGAY", caption)

    def test_internal_test_alert_does_not_show_fake_original_post_link(self):
        post = ChannelPost(
            0, "🧪 KIỂM THỬ NỘI BỘ — Tai nghe Bluetooth giảm 35%", "", [],
            channel_username="cuongtruewireless", channel_label="KIỂM THỬ NỘI BỘ",
        )
        with patch("telegram_channel_watcher.send_message") as send_text:
            TelegramChannelWatcher._relay_post(post, "token", "123", kind="deal")
        message = send_text.call_args.args[2]
        self.assertIn("Tin giả lập nội bộ", message)
        self.assertNotIn("https://t.me/cuongtruewireless/0", message)
        self.assertNotIn("MUA NGAY", message)
        self.assertIsNone(send_text.call_args.kwargs.get("keyboard"))

    def test_full_text_delivery_does_not_depend_on_product_image_lookup(self):
        post = ChannelPost(51048, "Deal tai nghe Bluetooth\nGiảm 35%", "", ["https://www.lazada.vn/products/earbuds"])
        with patch.object(TelegramChannelWatcher, "_fetch_product_image") as fetch_image, patch("telegram_channel_watcher.send_photo") as send_photo, patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as send_text:
            result = TelegramChannelWatcher._relay_post(post, "token", "123", watcher=TelegramChannelWatcher("unused.json"))
        self.assertTrue(result)
        fetch_image.assert_not_called()
        send_photo.assert_not_called()
        self.assertIn("Deal tai nghe Bluetooth", send_text.call_args.args[2])
    def test_text_alert_has_no_purchase_or_expand_buttons(self):
        post = ChannelPost(51049, "Bug giá điện thoại", "", ["https://www.shopee.vn/product/123"])
        with patch("telegram_channel_watcher.send_message") as send_text:
            TelegramChannelWatcher._relay_post(post, "token", "123")
        send_text.assert_called_once()
        self.assertIn("Bug giá điện thoại", send_text.call_args.args[2])
        self.assertNotIn("MUA NGAY", send_text.call_args.args[2])
        self.assertNotIn("Xem thêm", send_text.call_args.args[2])
        self.assertIsNone(send_text.call_args.kwargs.get("keyboard"))

    def test_product_preview_image_is_only_fetched_from_supported_marketplaces(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=(CHANNEL_SOURCES[0],))
            with patch("telegram_channel_watcher.urllib.request.urlopen") as open_url:
                self.assertEqual(watcher._fetch_product_image("https://evil.example/item"), "")
                open_url.assert_not_called()

    def test_keyword_matching_is_case_insensitive_and_limited_to_agreed_terms(self):
        self.assertEqual(matching_keywords("⚠️ LỖI GIÁ tai nghe"), ("lỗi giá",))
        self.assertEqual(matching_keywords("BUG GIÁ cực mạnh"), ("bug giá",))
        self.assertEqual(matching_keywords("giá sốc, sale sâu"), ())
        self.assertEqual(matching_keywords("giá ảo và giá sập"), ("giá sập", "giá ảo"))

    def test_voucher_filter_self_test_matrix(self):
        results = voucher_filter_self_test()
        self.assertEqual(len(results), 18)
        self.assertTrue(all(item["passed"] for item in results), results)

    def test_percentage_and_discount_amount_thresholds_without_voucher_keywords(self):
        self.assertEqual(voucher_discount_percent("Voucher giảm 35% cho đơn hàng"), 35)
        self.assertEqual(voucher_discount_percent("Húp mã 35%, giảm tối đa 100K"), 35)
        self.assertEqual(voucher_discount_percent("Giảm 35 phần trăm"), 35)
        self.assertEqual(voucher_discount_percent("Sale 35 %"), 35)
        self.assertEqual(voucher_alert_kind("Mã giảm giá 49%"), "deal")
        self.assertEqual(voucher_alert_kind("Voucher 50%"), "deal")
        self.assertEqual(voucher_alert_kind("Coupon 70%"), "error")
        self.assertEqual(voucher_alert_kind("Sản phẩm giảm giá 70%"), "error")
        self.assertEqual(voucher_alert_kind("Húp mã giảm tối đa 500K"), "error")
        self.assertEqual(voucher_alert_kind("Giảm tối đa 500.000đ"), "error")
        self.assertEqual(voucher_alert_kind("Mã 25%, giảm tối đa 2 triệu"), "error")
        self.assertEqual(voucher_alert_kind("Voucher 25%, giảm đến 1.5tr"), "error")
        self.assertIsNone(voucher_alert_kind("Giá sản phẩm 500K"))
        self.assertIsNone(voucher_alert_kind("Giảm giá 20%"))

    def test_voucher_threshold_routes_to_correct_chat(self):
        deal_post = ChannelPost(53001, "Tai nghe có voucher giảm 35%")
        error_post = ChannelPost(53002, "Mã giảm giá 70% cho sạc Anker")
        watcher = TelegramChannelWatcher("unused.json", channels=(CHANNEL_SOURCES[0],))
        self.assertEqual(watcher._source_match(deal_post, CHANNEL_SOURCES[0])[0], "deal")
        self.assertEqual(watcher._source_match(error_post, CHANNEL_SOURCES[0])[0], "error")
        with patch("telegram_channel_watcher.send_message") as send_text:
            TelegramChannelWatcher._relay_post(
                deal_post, "token", "main-chat", kind="deal",
                error_chat_id="error-chat",
            )
            TelegramChannelWatcher._relay_post(
                error_post, "token", "main-chat", kind="error",
                error_chat_id="error-chat",
            )
        self.assertEqual(send_text.call_count, 2)
        self.assertEqual(send_text.call_args_list[0].args[1], "main-chat")
        self.assertEqual(send_text.call_args_list[1].args[1], "error-chat")
        self.assertIn("Mã giảm giá 70%", send_text.call_args_list[1].args[2])

    def test_manual_check_reads_channel_without_sending_or_advancing_cursor(self):
        with tempfile.TemporaryDirectory() as folder:
            state_path = Path(folder) / "state.json"
            state_path.write_text(
                '{"channels":{"cuongtruewireless":{"last_seen_id":51040}}}',
                encoding="utf-8",
            )
            watcher = TelegramChannelWatcher(state_path, channels=(CHANNEL_SOURCES[0],))
            posts = [
                ChannelPost(51041, "Lỗi giá tai nghe"),
                ChannelPost(51042, "Tin bình thường"),
                ChannelPost(51043, "Bug giá điện thoại"),
            ]
            with patch.object(watcher, "_fetch_page", return_value=posts), \
                 patch("telegram_channel_watcher.send_message") as send_text, \
                 patch("telegram_channel_watcher.send_photo") as send_image:
                result = watcher.check_now()
            self.assertTrue(result["ok"])
            self.assertEqual(result["mode"], "manual")
            self.assertEqual(result["posts_read"], 3)
            self.assertEqual(result["matched_visible"], 2)
            self.assertEqual(result["latest_post_id"], 51043)
            self.assertEqual(
                watcher._load_state()["channels"]["cuongtruewireless"]["last_seen_id"],
                51040,
            )
            send_text.assert_not_called()
            send_image.assert_not_called()
            self.assertEqual(watcher.get_diagnostics()["mode"], "manual")

    def test_failed_manual_check_is_saved_as_unhealthy(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=(CHANNEL_SOURCES[0],))
            with patch.object(watcher, "_fetch_page", side_effect=RuntimeError("HTTP 503")):
                result = watcher.check_now()
            self.assertFalse(result["ok"])
            diagnostic = watcher.get_diagnostics()
            self.assertFalse(diagnostic["ok"])
            self.assertIn("HTTP 503", diagnostic["channels"][0]["error"])

    def test_available_channel_presets_accept_normal_deals(self):
        # Presets are examples only; the live watcher accepts any user-enabled
        # channel list and is not limited to a fixed number of sources.
        self.assertGreater(len(CHANNEL_SOURCES), 0)
        self.assertEqual(
            len({source.username for source in CHANNEL_SOURCES}),
            len(CHANNEL_SOURCES),
        )
        self.assertTrue(all(not source.error_only for source in CHANNEL_SOURCES))

    def test_poll_uses_all_enabled_channels_without_a_fixed_seven_channel_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            channels = tuple(
                ChannelSource(f"dealchannel{i}", f"Deal channel {i}")
                for i in range(1, 10)
            )
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=channels)
            posts = {
                source.url: [ChannelPost(1000 + index, "Bài mới", channel_username=source.username)]
                for index, source in enumerate(channels)
            }
            with patch.object(watcher, "_fetch_page", side_effect=lambda url: posts[url]) as fetch_page:
                result = watcher.poll("token", "123")
            self.assertEqual(result["channels_total"], len(channels))
            self.assertEqual(result["channels_ok"], len(channels))
            self.assertEqual(fetch_page.call_count, len(channels))

    def test_first_poll_sets_baseline_and_ignores_all_existing_posts(self):
        with tempfile.TemporaryDirectory() as folder:
            state_path = Path(folder) / "state.json"
            watcher = TelegramChannelWatcher(
                state_path, channels=(CHANNEL_SOURCES[0], CHANNEL_SOURCES[1])
            )
            posts_by_channel = {
                CHANNEL_SOURCES[0].url: [
                    ChannelPost(51044, "Lỗi giá cũ tai nghe"),
                    ChannelPost(51045, "Tai nghe sale 199.000đ"),
                ],
                CHANNEL_SOURCES[1].url: [
                    ChannelPost(
                        61001, "Deal Anker sạc 99.000đ",
                        links=["https://www.lazada.vn/products/anker"],
                        channel_username="ankervn",
                    ),
                ],
            }
            with patch.object(watcher, "_fetch_page", side_effect=lambda url: posts_by_channel[url]), \
                 patch("telegram_channel_watcher.send_message") as send_text, \
                 patch("telegram_channel_watcher.send_photo") as send_image:
                result = watcher.poll("token", "123")
            self.assertTrue(result["baseline"])
            self.assertEqual(result["sent"], 0)
            self.assertEqual(result["new_posts"], 0)
            self.assertEqual(result["channels_ok"], 2)
            send_text.assert_not_called()
            send_image.assert_not_called()

    def test_only_new_matching_posts_are_relayed_and_cursor_advances(self):
        with tempfile.TemporaryDirectory() as folder:
            state_path = Path(folder) / "state.json"
            state_path.write_text('{"channels":{"cuongtruewireless":{"last_seen_id":51044}}}', encoding="utf-8")
            watcher = TelegramChannelWatcher(state_path, channels=(CHANNEL_SOURCES[0],))
            posts = [ChannelPost(51044, "Lỗi giá cũ"), ChannelPost(51045, "⚠️ Lỗi giá tai nghe\nGiá ảo 99.000đ", "https://cdn.example/photo.jpg"), ChannelPost(51046, "Sale bình thường")]
            with patch.object(watcher, "_fetch_page", return_value=posts), patch("telegram_channel_watcher.send_photo") as send_image, patch("telegram_channel_watcher.send_message") as send_text:
                result = watcher.poll("token", "123")
            self.assertEqual(result["new_posts"], 2)
            self.assertEqual(result["matched"], 1)
            self.assertEqual(result["sent"], 1)
            self.assertEqual(result["last_seen_id"], 51046)
            send_image.assert_called_once()
            # The first literal phrase starts the 60-second quiet gate; it does not alert yet.
            send_text.assert_not_called()
            send_text.assert_not_called()
            self.assertIn("Lỗi giá", send_image.call_args.args[3])
            self.assertIn("literal_error_gate_started_at", watcher._load_state())
    def test_failed_delivery_does_not_advance_past_failed_post(self):
        with tempfile.TemporaryDirectory() as folder:
            state_path = Path(folder) / "state.json"
            state_path.write_text(
                '{"channels":{"cuongtruewireless":{"last_seen_id":51044}}}',
                encoding="utf-8",
            )
            watcher = TelegramChannelWatcher(state_path, channels=(CHANNEL_SOURCES[0],))
            posts = [
                ChannelPost(51044, "Bài cũ"),
                ChannelPost(51045, "Bug giá tai nghe", "https://cdn.example/photo.jpg"),
            ]
            with (
                patch.object(watcher, "_fetch_page", return_value=posts),
                patch("telegram_channel_watcher.send_photo", side_effect=RuntimeError("photo failed")) as send_photo,
                patch("telegram_channel_watcher.send_message", side_effect=RuntimeError("text failed")),
            ):
                result = watcher.poll("token", "123")
            self.assertEqual(len(result["errors"]), 1)
            send_photo.assert_called_once()
            self.assertEqual(
                watcher._load_state()["channels"]["cuongtruewireless"]["last_seen_id"],
                51044,
            )

    def test_parser_preserves_each_channel_identity(self):
        html = '''
        <div class="tgme_widget_message" data-post="ankervn/123">
          <div class="tgme_widget_message_text">Sạc Anker sale</div>
        </div>
        '''
        post = parse_channel_posts(html, "ankervn")[0]
        self.assertEqual(post.channel_username, "ankervn")
        self.assertEqual(post.url, "https://t.me/ankervn/123")

    def test_technology_posts_do_not_need_discount_price_or_deal_keywords(self):
        self.assertEqual(classify_product("RTX 5060 Asus"), "Linh kiện PC")
        self.assertTrue(is_relevant_deal("RTX 5060 Asus"))
        self.assertTrue(is_relevant_deal("Tai nghe Anker"))
        self.assertTrue(is_relevant_deal("Củ sạc UGREEN"))
        self.assertTrue(is_relevant_deal(
            "Sản phẩm mới",
            ["https://www.shopee.vn/product/123"],
        ))
        # Keep unrelated viral chatter and non-technology products out.
        self.assertFalse(is_relevant_deal("Chúc mừng sinh nhật mọi người"))
        # A supported marketplace product URL is sufficient even when
        # the post text does not identify the product category.
        self.assertTrue(is_relevant_deal(
            "Bình giữ nhiệt hàng mới",
            ["https://www.lazada.vn/products/binh"],
        ))

    def test_multi_channel_cursors_are_independent_and_baseline_old_posts(self):
        with tempfile.TemporaryDirectory() as folder:
            sources = (CHANNEL_SOURCES[1], CHANNEL_SOURCES[2])
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=sources)
            posts_by_channel = {
                sources[0].url: [ChannelPost(100, "Anker charger sale", links=["https://www.lazada.vn/products/anker"], channel_username=sources[0].username)],
                sources[1].url: [ChannelPost(200, "Cáp sạc 140W giá 81.500đ", links=["https://www.lazada.vn/products/cap"], channel_username=sources[1].username)],
            }
            with patch.object(watcher, "_fetch_page", side_effect=lambda url: posts_by_channel[url]), \
                 patch("telegram_channel_watcher.send_message") as send_text:
                first = watcher.poll("token", "123")
            self.assertTrue(first["baseline"])
            self.assertEqual(first["channels_ok"], 2)
            self.assertEqual(first["sent"], 0)
            state = watcher._load_state()
            self.assertEqual(state["channels"][sources[0].username]["last_seen_id"], 100)
            self.assertEqual(state["channels"][sources[1].username]["last_seen_id"], 200)
            send_text.assert_not_called()

    def test_poll_fetches_channels_concurrently_and_processes_first_ready_channel_first(self):
        import time
        with tempfile.TemporaryDirectory() as folder:
            sources = (CHANNEL_SOURCES[1], CHANNEL_SOURCES[2])
            state_path = Path(folder) / "state.json"
            state_path.write_text(
                '{"channels":{"ankervn":{"last_seen_id":100},"congdongchoisacvn":{"last_seen_id":200}}}',
                encoding="utf-8",
            )
            watcher = TelegramChannelWatcher(state_path, channels=sources)
            posts_by_channel = {
                sources[0].url: [
                    ChannelPost(100, "old", channel_username=sources[0].username),
                    ChannelPost(
                        101, "Anker Soundcore Q20i deal 499.000đ",
                        links=["https://www.lazada.vn/products/q20i"],
                        channel_username=sources[0].username,
                    ),
                ],
                sources[1].url: [
                    ChannelPost(200, "old", channel_username=sources[1].username),
                    ChannelPost(
                        201, "Cáp sạc Ugreen sale 199.000đ",
                        links=["https://www.lazada.vn/products/ugreen"],
                        channel_username=sources[1].username,
                    ),
                ],
            }
            def fetch(url):
                time.sleep(0.08 if url == sources[0].url else 0.01)
                return posts_by_channel[url]
            sent = []
            def capture(_token, _chat, message, **_kwargs):
                sent.append(message)
                return {"ok": True}
            with patch.object(watcher, "_fetch_page", side_effect=fetch), \
                 patch.object(watcher, "_fetch_product_image", return_value=""), \
                 patch("telegram_channel_watcher.send_message", side_effect=capture):
                result = watcher.poll("token", "123")
            self.assertEqual(result["sent"], 2)
            self.assertIn("@congdongchoisacvn", sent[0])
            self.assertIn("@ankervn", sent[1])

    def test_cross_channel_duplicate_window_expires_after_twenty_minutes(self):
        import json
        import time
        with tempfile.TemporaryDirectory() as folder:
            state_path = Path(folder) / "state.json"
            now = time.time()
            state_path.write_text(json.dumps({
                "sent_deal_signatures": [
                    {"tokens": ["anker", "soundcore", "q20i"], "prices": [499000],
                     "links": ["https://www.lazada.vn/products/q20i"],
                     "kind": "deal", "timestamp": now - 30 * 60},
                    {"tokens": ["anker", "soundcore", "q20i"], "prices": [499000],
                     "links": ["https://www.lazada.vn/products/q20i"],
                     "kind": "deal", "timestamp": now - 10 * 60},
                ],
                "sent_fingerprints": {
                    "older-than-window": now - 30 * 60,
                    "inside-window": now - 10 * 60,
                },
            }), encoding="utf-8")
            watcher = TelegramChannelWatcher(state_path, channels=(CHANNEL_SOURCES[0],))
            self.assertEqual(len(watcher._load_sent_deals()), 1)
            self.assertEqual(watcher._load_sent_deals()[0]["timestamp"], now - 10 * 60)
            self.assertEqual(watcher._seen_fingerprints(), {"inside-window": now - 10 * 60})

    def test_near_duplicate_deal_from_another_channel_is_suppressed(self):
        with tempfile.TemporaryDirectory() as folder:
            sources = (CHANNEL_SOURCES[1], CHANNEL_SOURCES[2])
            state_path = Path(folder) / "state.json"
            state_path.write_text(
                '{"channels":{"ankervn":{"last_seen_id":100},"congdongchoisacvn":{"last_seen_id":200}}}',
                encoding="utf-8",
            )
            watcher = TelegramChannelWatcher(state_path, channels=sources)
            posts_by_channel = {
                sources[0].url: [
                    ChannelPost(100, "old", channel_username="ankervn"),
                    ChannelPost(
                        101, "Anker Soundcore Q20i giá gốc 899.000đ, sale còn 499.000đ",
                        links=["https://www.lazada.vn/products/q20i?utm_source=ankervn"],
                        channel_username="ankervn",
                    ),
                ],
                sources[1].url: [
                    ChannelPost(200, "old", channel_username="congdongchoisacvn"),
                    ChannelPost(
                        201, "Deal ngon Soundcore Q20i - giá 499k",
                        links=["https://www.lazada.vn/products/q20i?utm_source=community"],
                        channel_username="congdongchoisacvn",
                    ),
                ],
            }
            with patch.object(watcher, "_fetch_page", side_effect=lambda url: posts_by_channel[url]), \
                 patch.object(watcher, "_fetch_product_image", return_value=""), \
                 patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as send_text:
                result = watcher.poll("token", "123")
            self.assertEqual(result["sent"], 1)
            self.assertEqual(result["duplicates"], 1)
            send_text.assert_called_once()

    def test_concurrent_cross_channel_duplicate_is_forwarded_only_once(self):
        import threading
        with tempfile.TemporaryDirectory() as folder:
            sources = (CHANNEL_SOURCES[1], CHANNEL_SOURCES[2])
            state_path = Path(folder) / "state.json"
            state_path.write_text(
                '{"channels":{"ankervn":{"last_seen_id":100},"congdongchoisacvn":{"last_seen_id":200}}}',
                encoding="utf-8",
            )
            watcher = TelegramChannelWatcher(state_path, channels=sources)
            shared_link = "https://www.lazada.vn/products/anker-q20i"
            barrier = threading.Barrier(2)
            posts_by_channel = {
                sources[0].url: [
                    ChannelPost(100, "old", channel_username="ankervn"),
                    ChannelPost(
                        101, "Anker Soundcore Q20i sale 499.000đ",
                        links=[shared_link + "?utm_source=ankervn"],
                        channel_username="ankervn",
                    ),
                ],
                sources[1].url: [
                    ChannelPost(200, "old", channel_username="congdongchoisacvn"),
                    ChannelPost(
                        201, "Deal ngon Soundcore Q20i - giá 499k",
                        links=[shared_link + "?utm_source=community"],
                        channel_username="congdongchoisacvn",
                    ),
                ],
            }
            def fetch(url):
                barrier.wait(timeout=3)
                return posts_by_channel[url]
            sent = []
            def capture(_token, _chat, message, **_kwargs):
                sent.append(message)
                return {"ok": True}
            with patch.object(watcher, "_fetch_page", side_effect=fetch), \
                 patch.object(watcher, "_fetch_product_image", return_value=""), \
                 patch("telegram_channel_watcher.send_message", side_effect=capture):
                result = watcher.poll("token", "123")
            self.assertEqual(result["sent"], 1)
            self.assertEqual(result["duplicates"], 1)
            self.assertEqual(len(sent), 1)

    def test_error_price_repost_is_not_suppressed_after_normal_deal(self):
        import time
        with tempfile.TemporaryDirectory() as folder:
            sources = (CHANNEL_SOURCES[1], CHANNEL_SOURCES[2])
            state_path = Path(folder) / "state.json"
            state_path.write_text(
                '{"channels":{"ankervn":{"last_seen_id":100},"congdongchoisacvn":{"last_seen_id":200}}}',
                encoding="utf-8",
            )
            watcher = TelegramChannelWatcher(state_path, channels=sources)
            shared_link = "https://www.lazada.vn/products/anker-q20i"
            posts_by_channel = {
                sources[0].url: [
                    ChannelPost(100, "old", channel_username="ankervn"),
                    ChannelPost(
                        101, "Anker Soundcore Q20i sale 499.000đ",
                        links=[shared_link], channel_username="ankervn",
                    ),
                ],
                sources[1].url: [
                    ChannelPost(200, "old", channel_username="congdongchoisacvn"),
                    ChannelPost(
                        201, "Anker Soundcore Q20i - lỗi giá 499k",
                        links=[shared_link], channel_username="congdongchoisacvn",
                    ),
                ],
            }
            sent = []
            def fetch(url):
                time.sleep(0.01 if url == sources[0].url else 0.08)
                return posts_by_channel[url]
            def capture(_token, chat_id, message, **_kwargs):
                sent.append((chat_id, message))
                return {"ok": True}
            with patch.object(watcher, "_fetch_page", side_effect=fetch), \
                 patch.object(watcher, "_fetch_product_image", return_value=""), \
                 patch("telegram_channel_watcher.send_message", side_effect=capture):
                result = watcher.poll("token", "main-chat", "error-chat")
            self.assertEqual(result["sent"], 2)
            deal_messages = [(chat, message) for chat, message in sent if "Anker Soundcore Q20i - " in message]
            reminder_messages = [(chat, message) for chat, message in sent if "LỖI GIÁ, LỖI GIÁ" in message]
            self.assertEqual(len(deal_messages), 1)
            self.assertEqual(deal_messages[0][0], "error-chat")
            # Only one literal phrase appeared, so it starts (but does not pass) the quiet gate.
            self.assertEqual(reminder_messages, [])
            self.assertIn("literal_error_gate_started_at", watcher._load_state())

    def test_multi_channel_poll_relays_new_deal_with_source_and_product_link(self):
        with tempfile.TemporaryDirectory() as folder:
            sources = (CHANNEL_SOURCES[1], CHANNEL_SOURCES[2])
            state_path = Path(folder) / "state.json"
            state_path.write_text(
                '{"channels":{"ankervn":{"last_seen_id":100},"congdongchoisacvn":{"last_seen_id":200}}}',
                encoding="utf-8",
            )
            watcher = TelegramChannelWatcher(state_path, channels=sources)
            posts_by_channel = {
                sources[0].url: [ChannelPost(100, "Old", channel_username="ankervn")],
                sources[1].url: [
                    ChannelPost(200, "Old", channel_username="congdongchoisacvn"),
                    ChannelPost(
                        201, "Cáp sạc nhanh 140W sale còn 81.500đ",
                        links=["https://www.lazada.vn/products/cap"],
                        channel_username="congdongchoisacvn",
                        channel_label="Cộng Đồng Chơi Sạc VN",
                    ),
                ],
            }
            with patch.object(watcher, "_fetch_page", side_effect=lambda url: posts_by_channel[url]), patch.object(watcher, "_fetch_product_image", return_value=""), patch("telegram_channel_watcher.send_message") as send_text:
                result = watcher.poll("token", "123")
            self.assertEqual(result["sent"], 1)
            self.assertEqual(result["new_posts"], 1)
            self.assertEqual(result["channels_ok"], 2)
            self.assertIn("Cộng Đồng Chơi Sạc VN", send_text.call_args.args[2])
            self.assertIn("https://t.me/congdongchoisacvn/201", send_text.call_args.args[2])


    def test_literal_error_price_gate_waits_sixty_seconds_then_sends_five_alerts(self):
        from telegram_channel_watcher import ERROR_PRICE_ALERT_TEXT
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json")
            with patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as send, \
                 patch.object(watcher, "_ensure_error_price_reminder_worker"):
                with patch("telegram_channel_watcher.time.time", side_effect=[1000, 1030, 1061]):
                    self.assertFalse(watcher._start_error_price_reminder("token", "main-chat", "error-chat"))
                    self.assertFalse(watcher._start_error_price_reminder("token", "main-chat", "error-chat"))
                    self.assertTrue(watcher._start_error_price_reminder("token", "main-chat", "error-chat"))
                self.assertEqual(send.call_count, 1)
                self.assertEqual(send.call_args.args[1], "error-chat")
                self.assertEqual(send.call_args.args[2], ERROR_PRICE_ALERT_TEXT)
                self.assertEqual(send.call_args.kwargs.get("parse_mode"), "HTML")
                for due_at in (1073, 1085, 1097, 1109):
                    with patch("telegram_channel_watcher.time.time", return_value=due_at):
                        self.assertEqual(
                            watcher._send_due_error_price_reminders("token", "main-chat", "error-chat"),
                            1,
                        )
                self.assertEqual(send.call_count, 5)
                self.assertTrue(all(call.args[1] == "error-chat" for call in send.call_args_list))
                self.assertNotIn("error_price_reminder", watcher._load_state())

    def test_error_price_reminder_resumes_after_watcher_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            state_path = Path(folder) / "state.json"
            first_watcher = TelegramChannelWatcher(state_path)
            with patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as first_send, \
                 patch.object(first_watcher, "_ensure_error_price_reminder_worker"):
                with patch("telegram_channel_watcher.time.time", side_effect=[1000, 1061]):
                    self.assertFalse(first_watcher._start_error_price_reminder("token", "main-chat", "error-chat"))
                    self.assertTrue(first_watcher._start_error_price_reminder("token", "main-chat", "error-chat"))
            self.assertEqual(first_send.call_count, 1)

            restarted_watcher = TelegramChannelWatcher(state_path)
            with patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as resumed_send, \
                 patch("telegram_channel_watcher.time.time", return_value=1073):
                self.assertEqual(
                    restarted_watcher._send_due_error_price_reminders(
                        "token", "main-chat", "error-chat"
                    ),
                    1,
                )
            self.assertEqual(resumed_send.call_args.args[1], "error-chat")
            self.assertEqual(
                restarted_watcher._load_state()["error_price_reminder"]["next_index"],
                2,
            )

    def test_error_price_reminder_respects_telegram_retry_after(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json")
            rate_limited = RuntimeError('{"parameters":{"retry_after":45}}')
            with patch("telegram_channel_watcher.send_message", side_effect=[rate_limited, rate_limited]) as send, \
                 patch.object(watcher, "_ensure_error_price_reminder_worker"):
                with patch("telegram_channel_watcher.time.time", side_effect=[1000, 1061]):
                    self.assertFalse(watcher._start_error_price_reminder("token", "main-chat", "error-chat"))
                    self.assertFalse(watcher._start_error_price_reminder("token", "main-chat", "error-chat"))
            self.assertEqual(send.call_count, 2)
            reminder = watcher._load_state()["error_price_reminder"]
            self.assertEqual(reminder["next_index"], 0)
            self.assertEqual(reminder["next_due"][0], 1106)

            with patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as retry_send, \
                 patch("telegram_channel_watcher.time.time", return_value=1106):
                self.assertEqual(
                    watcher._send_due_error_price_reminders(
                        "token", "main-chat", "error-chat"
                    ),
                    1,
                )
            self.assertEqual(retry_send.call_args.args[1], "error-chat")

    def test_error_price_posts_go_to_separate_chat_and_normal_deals_stay_main(self):
        error_post = ChannelPost(
            52001, "🚨 Lỗi giá tai nghe 99.000đ",
            links=["https://www.lazada.vn/products/earbuds"],
        )
        deal_post = ChannelPost(
            52002, "Tai nghe Bluetooth sale còn 299.000đ",
            links=["https://www.lazada.vn/products/earbuds2"],
        )
        with patch("telegram_channel_watcher.send_message") as send_text:
            self.assertTrue(TelegramChannelWatcher._relay_post(
                error_post, "token", "main-chat", kind="error",
                error_chat_id="-100-error-chat",
            ))
            self.assertTrue(TelegramChannelWatcher._relay_post(
                deal_post, "token", "main-chat", kind="deal",
                error_chat_id="-100-error-chat",
            ))
        self.assertEqual(send_text.call_count, 2)
        self.assertEqual(send_text.call_args_list[0].args[1], "-100-error-chat")
        error_message = send_text.call_args_list[0].args[2]
        error_lines = error_message.splitlines()
        self.assertIn("<b>Lỗi giá</b>", error_message)
        self.assertTrue(error_message.rstrip().endswith("💥"))
        self.assertIn("tai nghe 99.000đ", error_message)
        self.assertEqual(send_text.call_args_list[1].args[1], "main-chat")
        self.assertIn(deal_post.text, send_text.call_args_list[1].args[2])

    def test_error_price_posts_fall_back_to_main_chat_when_separate_chat_unset(self):
        post = ChannelPost(52003, "Bug giá tai nghe 99.000đ")
        with patch("telegram_channel_watcher.send_message") as send_text:
            TelegramChannelWatcher._relay_post(
                post, "token", "main-chat", kind="error", error_chat_id=""
            )
        self.assertEqual(send_text.call_args.args[1], "main-chat")



    def test_normalize_public_channel_username_and_links(self):
        watcher = TelegramChannelWatcher("unused.json")
        self.assertEqual(watcher.normalize_channel_username("@cuongtainghe"), "cuongtainghe")
        self.assertEqual(watcher.normalize_channel_username("https://t.me/cuongtainghe"), "cuongtainghe")
        self.assertEqual(watcher.normalize_channel_username("https://t.me/s/cuongtainghe"), "cuongtainghe")
        with self.assertRaises(ValueError):
            watcher.normalize_channel_username("https://example.com/cuongtainghe")
        with self.assertRaises(ValueError):
            watcher.normalize_channel_username("bad-name!")

    def test_check_one_channel_requires_posts_from_exact_requested_username(self):
        watcher = TelegramChannelWatcher("unused.json")
        posts = [ChannelPost(123, "Tai nghe deal", channel_username="cuongtainghe")]
        with patch.object(watcher, "_fetch_page", return_value=posts):
            result = watcher.check_channel_access("https://t.me/cuongtainghe")
        self.assertEqual(result["username"], "cuongtainghe")
        self.assertEqual(result["posts_read"], 1)
        with patch.object(watcher, "_fetch_page", return_value=[]):
            with self.assertRaises(RuntimeError):
                watcher.check_channel_access("cuongttainghe")

    def test_live_channel_list_can_be_replaced_without_restarting_watcher(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=(CHANNEL_SOURCES[0],))
            watcher.set_channels((CHANNEL_SOURCES[1], CHANNEL_SOURCES[2]))
            self.assertEqual(
                tuple(source.username for source in watcher.channels),
                ("ankervn", "congdongchoisacvn"),
            )

    def test_reenabled_channel_baseline_moves_to_latest_and_ignores_older_posts(self):
        with tempfile.TemporaryDirectory() as folder:
            state_path = Path(folder) / "state.json"
            watcher = TelegramChannelWatcher(state_path, channels=())
            posts = [
                ChannelPost(100, "Deal cũ", channel_username="ankervn"),
                ChannelPost(105, "Deal mới nhất", channel_username="ankervn"),
            ]
            with patch.object(watcher, "_fetch_page", return_value=posts):
                result = watcher.baseline_channel(ChannelSource("ankervn", "Anker"))
            self.assertEqual(result["latest_post_id"], 105)
            self.assertEqual(
                watcher._load_state()["channels"]["ankervn"]["last_seen_id"],
                105,
            )

    def test_poll_uses_updated_channels_and_rejects_empty_active_list(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
            watcher.set_channels((CHANNEL_SOURCES[1],))
            posts = [ChannelPost(777, "Bài hiện tại", channel_username="ankervn")]
            with patch.object(watcher, "_fetch_page", return_value=posts):
                result = watcher.poll("token", "123")
            self.assertEqual(result["channels_total"], 1)
            self.assertEqual(result["channels_ok"], 1)
            watcher.set_channels(())
            with self.assertRaisesRegex(RuntimeError, "Chưa có kênh"):
                watcher.poll("token", "123")


    def test_long_alert_sends_source_image_and_full_text_without_buttons(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=(CHANNEL_SOURCES[0],))
            long_description = "Deal tai nghe Anker. " + ("Mô tả chi tiết và điều kiện áp dụng. " * 20)
            post = ChannelPost(90001, long_description, "https://cdn.example/product.jpg", ["https://shopee.vn/product-example"], channel_username="cuongtruewireless", channel_label="Cuồng True Wireless")
            with patch("telegram_channel_watcher.send_photo") as send_photo, patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as send_text:
                result = watcher._relay_post(post, "token", "123", watcher=watcher, kind="deal")
            self.assertTrue(result)
            send_photo.assert_called_once()
            all_sent_text = send_photo.call_args.args[3] + "\n" + "\n".join(call.args[2] for call in send_text.call_args_list)
            self.assertIn("Deal tai nghe Anker.", all_sent_text)
            self.assertIn("Mô tả chi tiết và điều kiện áp dụng.", all_sent_text)
            self.assertNotIn("MUA NGAY", all_sent_text)
            self.assertNotIn("Xem thêm", all_sent_text)


if __name__ == "__main__":
    unittest.main()
