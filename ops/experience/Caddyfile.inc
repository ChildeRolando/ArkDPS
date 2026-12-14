# BEGIN ArkDPS experience receiver
@arkdps_private_metrics path /arkdps/experience /arkdps/experience/*
log_skip @arkdps_private_metrics
handle @arkdps_private_metrics {
    @arkdps_ingest {
        method POST
        path /arkdps/experience/v1/reports /arkdps/experience/v1/feedback /arkdps/experience/v1/forget
    }
    handle @arkdps_ingest {
        request_body {
            max_size 32768
        }
        uri strip_prefix /arkdps/experience
        reverse_proxy 127.0.0.1:9086 {
            header_up -Authorization
            header_up -Cookie
            header_up -X-Forwarded-For
            header_up -X-Real-IP
            header_up -Referer
            header_up -User-Agent
            transport http {
                dial_timeout 1s
                response_header_timeout 6s
            }
        }
    }
    respond 404
}
# END ArkDPS experience receiver
