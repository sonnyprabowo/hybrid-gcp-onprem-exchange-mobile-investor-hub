FROM golang:1.23-bookworm AS builder

WORKDIR /src
COPY go.mod go.sum ./
COPY main.go ./

RUN CGO_ENABLED=0 GOOS=linux GOARCH=amd64 \
    go build -trimpath -buildmode=pie -ldflags="-s -w -buildid=" -o /out/push-alert-dispatcher .

FROM gcr.io/distroless/base-debian12:nonroot

COPY --from=builder /out/push-alert-dispatcher /push-alert-dispatcher

USER nonroot:nonroot
EXPOSE 8082

ENTRYPOINT ["/push-alert-dispatcher"]
