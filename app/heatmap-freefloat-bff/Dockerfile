FROM golang:1.23-bookworm AS builder

WORKDIR /src
COPY go.mod go.sum ./
COPY main.go ./

RUN CGO_ENABLED=0 GOOS=linux GOARCH=amd64 \
    go build -trimpath -buildmode=pie -ldflags="-s -w -buildid=" -o /out/heatmap-freefloat-bff .

FROM gcr.io/distroless/base-debian12:nonroot

COPY --from=builder /out/heatmap-freefloat-bff /heatmap-freefloat-bff

USER nonroot:nonroot
EXPOSE 8081

ENTRYPOINT ["/heatmap-freefloat-bff"]
