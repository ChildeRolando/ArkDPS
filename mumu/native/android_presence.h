#pragma once

// Included in the engine worker only. The optional observation has its own
// clock, roots and budget. It cannot mutate a publication object, change a
// token or enter a replay lease. A missed sample is preferable to stale units.
static void observe_android_presence(Runtime& runtime, nlohmann::json& receipt) noexcept {
    auto* c=runtime.context;
    if (runtime.replay_active || JS_HasException(c))return;
    try {
        if (!receipt.contains("native_autochess_context") || !receipt.contains("native_publication") ||
            receipt.value("retry",false) || receipt.value("stopped",false) ||
            receipt.value("native_battle_state",0)!=2 || receipt.value("active",1)!=0)return;
        const auto activity=runtime.activity_generation.load(std::memory_order_acquire);
        if (runtime.active.load(std::memory_order_acquire))return;
        const auto sample=receipt.dump();
        ScopedJsValue global(c,JS_GetGlobalObject(c));
        ScopedJsValue endpoint(c,JS_GetPropertyStr(c,global.value,"__arkdpsAndroidPresence"));
        if (JS_IsException(endpoint.value))throw std::runtime_error("presence method unavailable");
        if (!JS_IsFunction(c,endpoint.value))return;
        ScopedJsValue point(c,JS_ParseJSON(c,sample.data(),sample.size(),"android-presence.json"));
        if (JS_IsException(point.value))throw std::runtime_error("presence point unavailable");
        ScopedJsValue result(c,JS_Call(c,endpoint.value,JS_UNDEFINED,1,&point.value));
        if (JS_IsException(result.value))throw std::runtime_error("presence sample unavailable");
        if (!JS_IsString(result.value) || runtime.active.load(std::memory_order_acquire) ||
            runtime.activity_generation.load(std::memory_order_acquire)!=activity)return;
        const auto encoded=string(c,result.value);
        if (encoded.size()>256*1024)return;
        auto observation=nlohmann::json::parse(encoded);
        if (observation.is_object())receipt.emplace("native_autochess_presence",std::move(observation));
    } catch (...) {
        if (JS_HasException(c))JS_FreeValue(c,JS_GetException(c));
    }
}
