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
#include "main/main_account.h"
#include "main/main_domain.h"

#include <vector>

namespace Core::Ghost {
namespace {

constexpr auto kGlobalEnabledKey = "custom.ghost.global_enabled";

[[nodiscard]] std::string Key(
		not_null<Main::Session*> session,
		Setting setting) {
	const auto suffix = [&]() -> std::string_view {
		switch (setting) {
		case Setting::Enabled: Unexpected("Global Ghost Mode key.");
		case Setting::HideOnline: return "hide_online";
		case Setting::HideTyping: return "hide_typing";
		case Setting::HideReadReceipts: return "hide_read_receipts";
		case Setting::HideVoicePlaybackReceipts:
			return "hide_voice_playback_receipts";
		case Setting::HideStoryViews: return "hide_story_views";
		case Setting::AutoOffline: return "auto_offline";
		case Setting::DirectSendOffline: return "direct_send_offline";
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

struct EffectiveState {
	bool online = false;
	bool typing = false;
	bool read = false;
	bool stories = false;
	bool autoOffline = false;
	bool directSend = false;
};

[[nodiscard]] EffectiveState Capture(not_null<Main::Session*> session) {
	return {
		HidesOnline(session),
		HidesTyping(session),
		HidesReadReceipts(session),
		HidesStoryViews(session),
		AutoOfflineEnabled(session),
		DirectSendOfflineEnabled(session),
	};
}

void ApplyTransitions(
		not_null<Main::Session*> session,
		EffectiveState before) {
	const auto after = Capture(session);
	if (!before.typing && after.typing) {
		session->sendProgressManager().cancelPendingTyping();
	}
	if (!before.read && after.read) {
		session->data().histories().cancelPendingPrivateReads();
	}
	if (!before.stories && after.stories) {
		session->data().stories().cancelPendingStoryViews();
	}
	if (before.online != after.online) {
		session->updates().updateOnline();
	}
	if (before.autoOffline != after.autoOffline
		|| before.directSend != after.directSend) {
		session->updates().refreshAutoOffline();
	}
}

} // namespace

bool GlobalEnabled() {
	return App().settings().readPref<bool>(kGlobalEnabledKey, true);
}

rpl::producer<bool> GlobalEnabledValue() {
	return rpl::single(rpl::empty) | rpl::then(
		App().settings().saveDelayedRequests()
	) | rpl::map([] {
		return GlobalEnabled();
	}) | rpl::distinct_until_changed();
}

void SetGlobalEnabled(bool value) {
	if (GlobalEnabled() == value) {
		return;
	}
	auto before = std::vector<
		std::pair<not_null<Main::Session*>, EffectiveState>>();
	for (const auto &[index, account] : App().domain().accounts()) {
		if (const auto session = account->maybeSession()) {
			before.emplace_back(session, Capture(session));
		}
	}
	App().settings().writePref<bool>(kGlobalEnabledKey, value);
	App().saveSettings();
	for (const auto &[session, state] : before) {
		ApplyTransitions(session, state);
	}
}

bool Get(not_null<Main::Session*> session, Setting setting) {
	if (setting == Setting::Enabled) {
		return GlobalEnabled();
	}
	return App().settings().readPref<bool>(
		Key(session, setting),
		setting != Setting::AutoOffline);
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

bool DirectSendOfflineEnabled(not_null<Main::Session*> session) {
	return HidesOnline(session) && Get(session, Setting::DirectSendOffline);
}

void Set(not_null<Main::Session*> session, Setting setting, bool value) {
	if (setting == Setting::Enabled) {
		SetGlobalEnabled(value);
		return;
	}
	if (Get(session, setting) == value) {
		return;
	}
	const auto before = Capture(session);
	App().settings().writePref<bool>(Key(session, setting), value);
	App().saveSettings();
	ApplyTransitions(session, before);
}

} // namespace Core::Ghost
