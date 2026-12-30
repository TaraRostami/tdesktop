/*
This file is part of Telegram Desktop,
the official desktop application for the Telegram messaging service.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

class PeerData;

namespace Main {
class Session;
} // namespace Main

namespace Core::Ghost {

enum class Setting {
	Enabled,
	HideOnline,
	HideTyping,
	HideReadReceipts,
	HideVoicePlaybackReceipts,
	HideStoryViews,
	AutoOffline,
	HideRecordingUpload,
};

[[nodiscard]] bool GlobalEnabled();
[[nodiscard]] rpl::producer<bool> GlobalEnabledValue();
void SetGlobalEnabled(bool value);
[[nodiscard]] bool EffectiveEnabled(not_null<Main::Session*> session);

[[nodiscard]] bool Get(not_null<Main::Session*> session, Setting setting);
[[nodiscard]] rpl::producer<bool> Value(
	not_null<Main::Session*> session,
	Setting setting);
void Set(not_null<Main::Session*> session, Setting setting, bool value);

[[nodiscard]] bool HidesOnline(not_null<Main::Session*> session);
[[nodiscard]] bool HidesTyping(not_null<Main::Session*> session);
[[nodiscard]] bool HidesRecordingUpload(not_null<Main::Session*> session);
[[nodiscard]] bool HidesReadReceipts(not_null<Main::Session*> session);
[[nodiscard]] bool HidesReadReceipts(not_null<PeerData*> peer);
[[nodiscard]] bool HidesVoicePlaybackReceipts(not_null<PeerData*> peer);
[[nodiscard]] bool HidesStoryViews(not_null<Main::Session*> session);
[[nodiscard]] bool AutoOfflineEnabled(not_null<Main::Session*> session);

} // namespace Core::Ghost
