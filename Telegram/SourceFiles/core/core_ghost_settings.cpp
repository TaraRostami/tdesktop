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
		}
		Unexpected("Value in Ghost::Setting.");
	}();
	auto result = "custom.ghost." + std::to_string(session->uniqueId()) + ".";
	result.append(suffix);
	return result;
}

} // namespace

bool Get(not_null<Main::Session*> session, Setting setting) {
	return App().settings().readPref<bool>(
		Key(session, setting),
		setting != Setting::Enabled);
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

void Set(not_null<Main::Session*> session, Setting setting, bool value) {
	if (Get(session, setting) == value) {
		return;
	}
	const auto hidOnline = HidesOnline(session);
	const auto hidTyping = HidesTyping(session);
	App().settings().writePref<bool>(Key(session, setting), value);
	App().saveSettings();
	if (!hidTyping && HidesTyping(session)) {
		session->sendProgressManager().cancelPendingTyping();
	}
	if (hidOnline != HidesOnline(session)) {
		session->updates().updateOnline();
	}
}

} // namespace Core::Ghost
