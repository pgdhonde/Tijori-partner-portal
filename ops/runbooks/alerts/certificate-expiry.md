# Certificate expires soon

**Alert:** `CertificateExpiresSoon` (ticket). A public hostname's certificate expires within 14 days.

## Steps

1. Edge certificates are managed by Cloudflare and renew automatically, so an alert means renewal is
   failing. Check Cloudflare → SSL/TLS → Edge Certificates. Typical causes are CAA records and DNS
   validation.
2. Origin certificates (ACM, on the load balancer) also renew automatically, as long as their DNS
   validation records still exist. Check them with `aws acm describe-certificate`.
3. If renewal cannot be fixed within 7 days, issue a replacement manually and record it in the
   ticket.
