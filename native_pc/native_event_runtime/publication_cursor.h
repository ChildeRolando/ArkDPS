#pragma once
#include "json.hpp"
#include <algorithm>
#include <cstdint>
#include <optional>

namespace arkdps::delivery {
using Json = nlohmann::json;
// An engine projection is not a delivered reply. Each transport advances its
// cursor only after handing that exact contiguous page to the client.
struct Cursor {
    std::uint64_t queue_epoch = 0;
    std::uint64_t sequence_floor = 0;
    std::uint64_t wire_delivered = 0;

    void adopt(std::uint64_t epoch, std::uint64_t acknowledged, std::uint64_t floor) {
        if (queue_epoch != epoch) {
            // A reset floor bounds future reads, but cannot certify an ACK for discarded records.
            wire_delivered = (std::max)(acknowledged, floor);
        }
        queue_epoch = epoch;
        sequence_floor = floor;
    }

    bool can_ack(std::uint64_t sequence) const {
        return sequence <= wire_delivered && (queue_epoch == 1 || sequence > sequence_floor);
    }
};

inline std::optional<std::uint64_t> delivered_after_reply(const Json& request, const Json& result,
                                                 std::uint64_t delivered) {
    if (result.value("retry", false) || !result.value("error", Json()).is_null()
            || !result.contains("events") || !result.at("events").is_array()
            || !request.contains("after") || !request.at("after").is_number_unsigned()
            || !request.contains("through") || !request.at("through").is_number_unsigned())
        return std::nullopt;
    const auto after = request.at("after").get<std::uint64_t>();
    const auto through = request.at("through").get<std::uint64_t>();
    if (after > through || through - after != result.at("events").size()
            || (after > delivered && !(request.value("baseline", false) && through == after)))
        return std::nullopt;
    auto sequence = after;
    for (const auto& event : result.at("events"))
        if (!event.is_object() || !event.contains("sequence") || !event.at("sequence").is_number_unsigned()
                || event.at("sequence").get<std::uint64_t>() != ++sequence)
            return std::nullopt;
    return through;
}

inline bool skips_wire_prefix(const Json& request, std::uint64_t delivered) {
    if (!request.contains("after") || !request.at("after").is_number_unsigned()
            || request.at("after").get<std::uint64_t>() <= delivered)
        return false;
    return !(request.value("baseline", false) && request.contains("through")
             && request.at("through").is_number_unsigned() && request.at("after") == request.at("through"));
}

} // namespace arkdps::delivery
