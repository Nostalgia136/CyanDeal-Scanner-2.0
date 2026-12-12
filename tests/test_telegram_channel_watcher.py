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


class TelegramChannelWatcherCheckpointTests(unittest.TestCase):
    def test_state_callback_fires_for_checkpoint_writes_but_not_diagnostics(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json")
            snapshots = []
            watcher.set_state_callback(lambda state: snapshots.append(dict(state)))
            watcher._save_cursor(123, "deal_channel")
            self.assertEqual(snapshots[-1]["channels"]["deal_channel"]["last_seen_id"], 123)
            before = len(snapshots)
            watcher._record_diagnostics({"channels_total": 1})
            self.assertEqual(len(snapshots), before)

    def test_replace_state_restores_checkpoint_without_cloud_echo(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json")
            snapshots = []
            watcher.set_state_callback(lambda state: snapshots.append(dict(state)))
            state = {
                "channels": {"deal_channel": {"last_seen_id": 456}},
                "sent_fingerprints": {"abc": 123.0},
            }
            watcher.replace_state(state)
            self.assertEqual(watcher.export_state(), state)
            self.assertEqual(snapshots, [])


class TelegramChannelWatcherTests(unittest.TestCase):
    def test_context_aware_error_price_filter_avoids_false_positives(self):
        cases = (
            ("Mã đã dùng 90%", "none"),
            ("Voucher đã sử dụng 95%", "none"),
            ("Giảm 50%", "error"),
            ("Giảm 50%, mã đã dùng 90%", "error"),
            ("Đã dùng 90%, giảm 30%", "none"),
            ("Kèo quỷ tai nghe Anker", "error"),
            ("Giá đáy lịch sử của SSD", "error"),
            ("Có phải lỗi giá không?", "none"),
            ("Không phải lỗi giá, chỉ là giá sale", "none"),
            ("Sạc giảm 35%", "deal"),
            ("Sạc giảm tối đa 500.000đ", "deal"),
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

    def test_relay_includes_category_product_link_and_purchase_button(self):
        post = ChannelPost(
            51047,
            "Lỗi giá tai nghe Bluetooth",
            "https://cdn.example/post.jpg",
            ["https://www.lazada.vn/products/earbuds"],
        )
        with patch("telegram_channel_watcher.send_photo", return_value={"ok": True}) as send_image, \
             patch("telegram_channel_watcher.send_message") as send_text:
            result = TelegramChannelWatcher._relay_post(post, "token", "123")
        self.assertTrue(result)
        send_image.assert_called_once()
        self.assertIn("<b>Lỗi giá</b> tai nghe Bluetooth", send_image.call_args.args[3])
        self.assertIn("Tai nghe", send_image.call_args.args[3])
        keyboard = send_image.call_args.kwargs["keyboard"]
        self.assertEqual(keyboard[0][0]["url"], "https://www.lazada.vn/products/earbuds")
        self.assertEqual(keyboard[-1][0]["text"], "📖 Xem thêm")
        send_text.assert_not_called()

    def test_internal_test_alert_does_not_show_fake_original_post_link(self):
        post = ChannelPost(
            0,
            "🧪 KIỂM THỬ NỘI BỘ — Tai nghe Bluetooth giảm 35%",
            "",
            [],
            channel_username="cuongtruewireless",
            channel_label="KIỂM THỬ NỘI BỘ",
        )
        with patch("telegram_channel_watcher.send_message") as send_text:
            TelegramChannelWatcher._relay_post(post, "token", "123", kind="deal")
        message = send_text.call_args.args[2]
        self.assertIn("Tin giả lập nội bộ", message)
        self.assertNotIn("Bài gốc:", message)
        self.assertNotIn("/0", message)
        self.assertFalse(any(
            button.get("url", "").endswith("/0")
            for row in send_text.call_args.kwargs["keyboard"]
            for button in row
        ))

    def test_product_page_image_is_used_when_channel_post_has_no_photo(self):
        post = ChannelPost(
            51048,
            "Lỗi giá tai nghe Bluetooth",
            "",
            ["https://www.lazada.vn/products/earbuds"],
        )
        with patch.object(TelegramChannelWatcher, "_fetch_product_image",
                          return_value="https://cdn.example/product.jpg") as fetch_image, \
             patch("telegram_channel_watcher.send_photo", return_value={"ok": True}) as send_image:
            result = TelegramChannelWatcher._relay_post(
                post, "token", "123", watcher=TelegramChannelWatcher("unused.json")
            )
        self.assertTrue(result)
        fetch_image.assert_called_once_with("https://www.lazada.vn/products/earbuds")
        self.assertEqual(send_image.call_args.args[2], "https://cdn.example/product.jpg")

    def test_text_alert_includes_product_link_and_button_when_no_image(self):
        post = ChannelPost(
            51049,
            "Bug giá điện thoại",
            "",
            ["https://www.shopee.vn/product/123"],
        )
        with patch("telegram_channel_watcher.send_message") as send_text:
            TelegramChannelWatcher._relay_post(post, "token", "123")
        send_text.assert_called_once()
        self.assertIn("Điện thoại", send_text.call_args.args[2])
        keyboard = send_text.call_args.kwargs["keyboard"]
        self.assertEqual(keyboard[0][0]["url"], "https://www.shopee.vn/product/123")
        self.assertEqual(keyboard[-1][0]["text"], "📖 Xem thêm")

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
        self.assertEqual(len(results), 12)
        self.assertTrue(all(item["passed"] for item in results), results)

    def test_percentage_and_discount_amount_thresholds_without_voucher_keywords(self):
        self.assertEqual(voucher_discount_percent("Voucher giảm 35% cho đơn hàng"), 35)
        self.assertEqual(voucher_discount_percent("Húp mã 35%, giảm tối đa 100K"), 35)
        self.assertEqual(voucher_discount_percent("Giảm 35 phần trăm"), 35)
        self.assertEqual(voucher_discount_percent("Sale 35 %"), 35)
        self.assertEqual(voucher_alert_kind("Mã giảm giá 49%"), "deal")
        self.assertEqual(voucher_alert_kind("Voucher 50%"), "error")
        self.assertEqual(voucher_alert_kind("Coupon 70%"), "error")
        self.assertEqual(voucher_alert_kind("Sản phẩm giảm giá 70%"), "error")
        self.assertEqual(voucher_alert_kind("Húp mã giảm tối đa 500K"), "deal")
        self.assertEqual(voucher_alert_kind("Giảm tối đa 500.000đ"), "deal")
        self.assertEqual(voucher_alert_kind("Mã 25%, giảm tối đa 2 triệu"), "deal")
        self.assertEqual(voucher_alert_kind("Voucher 25%, giảm đến 1.5tr"), "deal")
        self.assertIsNone(voucher_alert_kind("Giá sản phẩm 500K"))
        self.assertIsNone(voucher_alert_kind("Giảm giá 20%"))

    def test_voucher_threshold_routes_to_correct_chat(self):
        deal_post = ChannelPost(53001, "Tai nghe có voucher giảm 35%")
        error_post = ChannelPost(53002, "Mã giảm giá 50% cho sạc Anker")
        watcher = TelegramChannelWatcher("unused.json", channels=(CHANNEL_SOURCES[0],))
        self.assertEqual(watcher._source_match(deal_post, CHANNEL_SOURCES[0])[0], "voucher")
        short_code_post = ChannelPost(53003, "Húp mã 35% cho tai nghe")
        self.assertEqual(watcher._source_match(short_code_post, CHANNEL_SOURCES[0])[0], "voucher")
        self.assertEqual(watcher._source_match(error_post, CHANNEL_SOURCES[0])[0], "error")
        with patch("telegram_channel_watcher.send_message") as send_text:
            TelegramChannelWatcher._relay_post(
                deal_post, "token", "main-chat", kind="voucher",
                error_chat_id="error-chat",
            )
            TelegramChannelWatcher._relay_post(
                error_post, "token", "main-chat", kind="error",
                error_chat_id="error-chat",
            )
        self.assertEqual(send_text.call_count, 2)
        self.assertEqual(send_text.call_args_list[0].args[1], "main-chat")
        self.assertIn("🎁", send_text.call_args_list[0].args[2])
        self.assertNotIn("Deal giảm 35%", send_text.call_args_list[0].args[2])
        self.assertEqual(send_text.call_args_list[1].args[1], "error-chat")
        self.assertIn("Mã giảm giá 50%", send_text.call_args_list[1].args[2])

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

    def test_all_seven_channels_accept_normal_deals(self):
        self.assertEqual(len(CHANNEL_SOURCES), 7)
        self.assertEqual(len({source.username for source in CHANNEL_SOURCES}), 7)
        self.assertTrue(all(not source.error_only for source in CHANNEL_SOURCES))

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
            state_path.write_text(
                '{"channels":{"cuongtruewireless":{"last_seen_id":51044}}}',
                encoding="utf-8",
            )
            watcher = TelegramChannelWatcher(state_path, channels=(CHANNEL_SOURCES[0],))
            posts = [
                ChannelPost(51044, "Lỗi giá cũ"),
                ChannelPost(
                    51045,
                    "⚠️ Lỗi giá tai nghe\nGiá ảo 99.000đ",
                    "https://cdn.example/photo.jpg",
                ),
                ChannelPost(51046, "Sale bình thường"),
            ]
            with patch.object(watcher, "_fetch_page", return_value=posts), \
                 patch("telegram_channel_watcher.send_photo", return_value={"ok": True}) as send_image, \
                 patch("telegram_channel_watcher.send_message") as send_text:
                result = watcher.poll("token", "123")
            self.assertEqual(result["new_posts"], 2)
            self.assertEqual(result["matched"], 1)
            self.assertEqual(result["sent"], 1)
            self.assertEqual(result["last_seen_id"], 51046)
            send_image.assert_called_once()
            self.assertIn("Lỗi giá", send_image.call_args.args[3])
            send_text.assert_called_once()
            reminder = send_text.call_args.args[2]
            self.assertIn("ĐANG CÓ DEAL LỖI GIÁ KÌA ANH", reminder)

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
            with patch.object(watcher, "_fetch_page", return_value=posts), \
                 patch("telegram_channel_watcher.send_photo", side_effect=RuntimeError("photo failed")), \
                 patch("telegram_channel_watcher.send_message", side_effect=RuntimeError("text failed")):
                result = watcher.poll("token", "123")
            self.assertEqual(len(result["errors"]), 1)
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
            forwarded = [
                item for item in sent
                if "ĐANG CÓ DEAL LỖI GIÁ KÌA ANH" not in item[1]
                and "VẪN ĐANG CÓ DEAL LỖI GIÁ KÌA ANH" not in item[1]
            ]
            self.assertEqual(len(forwarded), 2)
            self.assertEqual(forwarded[0][0], "main-chat")
            self.assertEqual(forwarded[1][0], "error-chat")
            self.assertIn("💥", forwarded[1][1])
            self.assertIn("Anker Soundcore Q20i - <b>lỗi giá</b> 499k", forwarded[1][1])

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


    def test_error_alert_does_not_inject_error_price_keyword_but_preserves_original_text(self):
        post = ChannelPost(
            52004, "Tai nghe lỗi giá 99.000đ",
            links=["https://www.lazada.vn/products/earbuds"],
        )
        with patch("telegram_channel_watcher.send_message") as send_text:
            TelegramChannelWatcher._relay_post(
                post, "token", "main-chat", kind="error",
                error_chat_id="error-chat",
            )
        message = send_text.call_args.args[2]
        self.assertNotIn("Nhóm lỗi giá", message)
        self.assertNotIn("Cảnh báo", message)
        self.assertIn("💥", message)
        self.assertIn("Tai nghe <b>lỗi giá</b> 99.000đ", message)

    def test_three_display_markers_and_voucher_error_priority(self):
        normal = ChannelPost(52010, "Tai nghe Anker giá tốt 299.000đ")
        voucher = ChannelPost(52011, "Tai nghe có voucher giảm 35%")
        voucher_error = ChannelPost(52012, "Tai nghe có voucher giảm 50%")

        with patch("telegram_channel_watcher.send_message") as send_text:
            TelegramChannelWatcher._relay_post(normal, "token", "main-chat")
            TelegramChannelWatcher._relay_post(voucher, "token", "main-chat")
            TelegramChannelWatcher._relay_post(voucher_error, "token", "main-chat")

        messages = [call.args[2] for call in send_text.call_args_list]
        self.assertTrue(messages[0].rstrip().endswith("🍀"))
        self.assertTrue(messages[1].rstrip().endswith("🎁"))
        self.assertTrue(messages[2].rstrip().endswith("💥"))
        for message in messages:
            self.assertNotIn("Deal thường", message)
            self.assertNotIn("Deal voucher", message)
            self.assertNotIn("Deal lỗi giá", message)
            self.assertNotIn("Nhóm lỗi giá", message)
        self.assertIn(voucher_error.text, messages[2])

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
        self.assertIn("💥", send_text.call_args_list[0].args[2])
        self.assertNotIn("Nhóm lỗi giá", send_text.call_args_list[0].args[2])
        self.assertIn("🚨 <b>Lỗi giá</b> tai nghe 99.000đ", send_text.call_args_list[0].args[2])
        self.assertEqual(send_text.call_args_list[1].args[1], "main-chat")
        self.assertIn("🍀", send_text.call_args_list[1].args[2])
        self.assertNotIn("Deal công nghệ", send_text.call_args_list[1].args[2])
        self.assertIn(deal_post.text, send_text.call_args_list[1].args[2])

    def test_explicit_loi_gia_post_title_first_bold_and_five_markers_at_end(self):
        post = ChannelPost(52020, "Tai nghe Sony - LỖI GIÁ chỉ còn 199K")
        with patch("telegram_channel_watcher.send_message") as send_text:
            TelegramChannelWatcher._relay_post(post, "token", "main-chat", kind="error")
        message = send_text.call_args.args[2]
        self.assertTrue(message.startswith("Tai nghe Sony"))
        self.assertIn("<b>LỖI GIÁ</b>", message)
        self.assertTrue(message.rstrip().endswith("💥💥💥💥💥"))
        self.assertNotIn("💥", message.splitlines()[0])

    def test_expanded_alert_keeps_classification_marker_after_product_links(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
            post = ChannelPost(
                52021, "Tai nghe Sony - lỗi giá chỉ còn 199K",
                links=["https://www.lazada.vn/products/sony-earbuds"],
            )
            with patch.object(watcher, "_fetch_product_image", return_value=""), \
                 patch("telegram_channel_watcher.send_message") as send_text:
                TelegramChannelWatcher._relay_post(
                    post, "token", "main-chat", watcher=watcher, kind="error"
                )
            keyboard = send_text.call_args.kwargs["keyboard"]
            expanded_key = keyboard[-1][0]["callback_data"].split(":", 1)[1]
            expanded = watcher.get_expanded_notification(expanded_key)
            self.assertIsNotNone(expanded)
            self.assertIn("🛒 Link từng sản phẩm:", expanded)
            self.assertTrue(expanded.rstrip().endswith("💥💥💥💥💥"))

    def test_error_price_reminder_runs_three_times_in_both_groups_and_respects_cooldown(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
            with patch("telegram_channel_watcher.send_message") as send_text:
                self.assertTrue(watcher._start_error_price_reminder(
                    "token", "normal-chat", "error-chat", now=1000
                ))
                self.assertEqual(
                    [call.args[1] for call in send_text.call_args_list],
                    ["normal-chat", "error-chat"],
                )
                self.assertFalse(watcher._start_error_price_reminder(
                    "token", "normal-chat", "error-chat", now=1100
                ))
                self.assertEqual(watcher._send_due_error_price_reminders(
                    "token", "normal-chat", "error-chat", now=1299
                ), 0)
                self.assertEqual(watcher._send_due_error_price_reminders(
                    "token", "normal-chat", "error-chat", now=1300
                ), 1)
                self.assertEqual(watcher._send_due_error_price_reminders(
                    "token", "normal-chat", "error-chat", now=1600
                ), 1)
                self.assertEqual(send_text.call_count, 6)
                self.assertFalse(watcher._start_error_price_reminder(
                    "token", "normal-chat", "error-chat", now=1899
                ))
                self.assertTrue(watcher._start_error_price_reminder(
                    "token", "normal-chat", "error-chat", now=1900
                ))
                self.assertEqual(send_text.call_count, 8)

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

if __name__ == "__main__":
    unittest.main()
