#pragma once
#include <cstdio>
#include <initializer_list>
#include <string_view>

namespace arkdps::android {
// The launch thread and Ready() serialize through Channel::serial. The
// diagnostic outlives a failed VM, but grants no channel or cursor rights.
enum class StartupPhase { worker, readiness, cursor, publish };
struct StartupFailure {
    char reply[192]{};

    void record(StartupPhase phase, const char* what=nullptr) noexcept {
        constexpr const char* phases[]={"worker","readiness","cursor","publish"};
        // Do not transport exception messages, process data, or dynamic paths.
        // Only a bounded line in an embedded script is useful for diagnosis.
        const std::string_view error=what?what:"";
        const char* script="none";
        unsigned line=0;
        for (const char* file:{"event-probe.js","native-bridge.js","native-publication.js","native-cold-plan.js"}) {
            const std::string_view name=file;
            const auto at=error.find(name);
            if(at==error.npos)continue;
            auto rest=error.substr(at+name.size());
            if(rest.empty() || rest[0]!=':')continue;
            rest.remove_prefix(1);
            const auto end=rest.find_first_not_of("0123456789");
            const auto n=end==rest.npos ? rest.size() : end;
            if(!n || n>6 || (n<rest.size() && rest[n]!=':' && rest[n]!=')' && rest[n]!='\n'))continue;
            for(char digit:rest.substr(0,n))line=line*10+(digit-'0');
            if(line){script=file;break;}
        }
        std::snprintf(reply,sizeof(reply),
            R"({"ready":false,"error":"Android native worker initialization failed [%s %s:%u]"})",
            phases[static_cast<unsigned>(phase)],script,line);
    }
};
}
