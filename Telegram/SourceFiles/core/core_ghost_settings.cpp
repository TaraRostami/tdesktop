/*
This file is part of Telegram Desktop,
the official desktop application for the Telegram messaging service.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "core/core_ghost_settings.h"

#include "api/api_send_progress.h"
#include "api/api_updates.h"
#include "core/application.h"
#include "core/core_settings.h"
#include "data/data_histories.h"
#include "data/data_peer.h"
#include "data/data_session.h"
#include "data/data_stories.h"
#include "main/main_session.h"

namespace Core::Ghost {
namespace {

[[nodiscard]] std::string Key(
		not_null<Main::Session*> session,
		Setting setting) {
	const auto suffix = [&]() -> std::string_view {
		switch (setting) {
		case Setting::Enabled: return "enabled";
		case Setting::HideOnline: return "hide_online";
		case Setting::HideTyping: return "hide_typing";
		case Setting::HideReadReceipts: return "hide_read_receipts";
		case Setting::HideVoicePlaybackReceipts:
			return "hide_voice_playback_receipts";
		case Setting::HideStoryViews: return "hide_story_views";
		case Setting::AutoOffline: return "auto_offline";
		}
		Unexpected("Value in Ghost::Setting.");
	}();
	auto result = "custom.ghost." + std::to_string(session->uniqueId()) + ".";
	result.append(suffix);
	return result;
}

[[nodiscard]] bool IsPrivateChat(not_null<PeerData*> peer) {
	return peer->isUser() && !peer->isBot() && !peer->isSelf();
}

} // namespace

bool Get(not_null<Main::Session*> session, Setting setting) {
	return App().settings().readPref<bool>(
		Key(session, setting),
		setting != Setting::Enabled && setting != Setting::AutoOffline);
}

rpl::producer<bool> Value(
		not_null<Main::Session*> session,
		Setting setting) {
	return rpl::single(rpl::empty) | rpl::then(
		App().settings().saveDelayedRequests()
	) | rpl::map([=] {
		return Get(session, setting);
	}) | rpl::distinct_until_changed();
}

bool HidesOnline(not_null<Main::Session*> session) {
	return Get(session, Setting::Enabled)
		&& Get(session, Setting::HideOnline);
}

bool HidesTyping(not_null<Main::Session*> session) {
	return Get(session, Setting::Enabled)
		&& Get(session, Setting::HideTyping);
}

bool HidesReadReceipts(not_null<Main::Session*> session) {
	return Get(session, Setting::Enabled)
		&& Get(session, Setting::HideReadReceipts);
}

bool HidesReadReceipts(not_null<PeerData*> peer) {
	return IsPrivateChat(peer) && HidesReadReceipts(&peer->session());
}

bool HidesVoicePlaybackReceipts(not_null<PeerData*> peer) {
	return IsPrivateChat(peer)
		&& Get(&peer->session(), Setting::Enabled)
		&& Get(&peer->session(), Setting::HideVoicePlaybackReceipts);
}

bool HidesStoryViews(not_null<Main::Session*> session) {
	return Get(session, Setting::Enabled)
		&& Get(session, Setting::HideStoryViews);
}

bool AutoOfflineEnabled(not_null<Main::Session*> session) {
	return HidesOnline(session) && Get(session, Setting::AutoOffline);
}

void Set(not_null<Main::Session*> session, Setting setting, bool value) {
	if (Get(session, setting) == value) {
		return;
	}
	const auto hidOnline = HidesOnline(session);
	const auto hidTyping = HidesTyping(session);
	const auto hidReadReceipts = HidesReadReceipts(session);
	const auto hidStoryViews = HidesStoryViews(session);
	const auto autoOffline = AutoOfflineEnabled(session);
	App().settings().writePref<bool>(Key(session, setting), value);
	App().saveSettings();
	if (!hidTyping && HidesTyping(session)) {
		session->sendProgressManager().cancelPendingTyping();
	}
	if (!hidReadReceipts && HidesReadReceipts(session)) {
		session->data().histories().cancelPendingPrivateReads();
	}
	if (!hidStoryViews && HidesStoryViews(session)) {
		session->data().stories().cancelPendingStoryViews();
	}
	if (hidOnline != HidesOnline(session)) {
		session->updates().updateOnline();
	}
	if (autoOffline != AutoOfflineEnabled(session)) {
		session->updates().refreshAutoOffline();
	}
}

} // namespace Core::Ghost
