#!/usr/bin/python3
"""Set MediaWiki admin password

Option:
    --pass=     unless provided, will ask interactively
    --domain=   unless provided, will ask interactively
                hostname or IP address used to open MediaWiki
"""

import re
import sys
import getopt
import ipaddress
import os
from urllib.parse import urlsplit
from libinithooks import inithooks_cache
import subprocess

from libinithooks.dialog_wrapper import Dialog


def usage(s=None):
    if s:
        print("Error:", s, file=sys.stderr)
    print("Syntax: %s [options]" % sys.argv[0], file=sys.stderr)
    print(__doc__, file=sys.stderr)
    sys.exit(1)


def wiki_address(value):
    """Return a safe HTTPS authority used by visitors to this wiki."""
    error = "Enter the hostname or IP address people use to open MediaWiki."
    if value.strip().upper() == 'DEFAULT':
        return None, error
    try:
        address = urlsplit(value.strip() if '://' in value else '//' + value.strip())
        host, port = address.hostname, address.port
    except ValueError:
        return None, error
    if (not host or port == 0 or address.scheme not in ('', 'https') or
            address.username or address.password or address.path not in ('', '/') or
            address.query or address.fragment):
        return None, error
    host = host.lower().rstrip('.')
    if host in ('example.com', 'www.example.com'):
        return None, error
    try:
        ip = ipaddress.ip_address(host)
        host = f'[{ip}]' if ip.version == 6 else str(ip)
    except ValueError:
        if (len(host) > 253 or not all(re.fullmatch(
                r'(?!-)[a-z0-9-]{1,63}(?<!-)', label) for label in host.split('.'))):
            return None, error
    return host + (f':{port}' if port and port != 443 else ''), None


def reset_password(password: str, username: str = "Admin") -> str:
    """Set mediawiki password.

    Returns either "success" or process stderr.
    """
    change_password = subprocess.run(
        [
            "php",
            "maintenance/run.php",
            "changePassword",
            "--user=" + username,
            "--passwordstdin"],
        input=password,
        capture_output=True,
        text=True,
        cwd="/var/www/mediawiki",
    )
    if (
        change_password.returncode == 0
        and change_password.stdout.startswith("Password set for ")
    ):
        return "success"
    return (
        change_password.stderr.strip()
        or change_password.stdout.strip()
        or f"changePassword exited {change_password.returncode}"
    )


def main():
    try:
        opts, args = getopt.gnu_getopt(sys.argv[1:], "h", ['help', 'pass=', 'domain='])
    except getopt.GetoptError as e:
        usage(e)

    password = ""
    domain = ""
    for opt, val in opts:
        if opt in ('-h', '--help'):
            usage()
        elif opt == '--pass':
            password = val
        elif opt == '--domain':
            domain = val

    configure_password = True
    configure_address = True
    username = "Admin"
    if os.environ.get('_TURNKEY_RECONFIGURE'):
        d = Dialog('TurnKey Linux - Reconfigure')
        choice = d.menu(
            "MediaWiki settings",
            "Choose the setting to change.",
            [("address", "Site address"), ("password", "Account password")])
        configure_password = choice == "password"
        configure_address = choice == "address"
        password = ""
        domain = ""
        if configure_password:
            while True:
                username = d.get_input(
                    "MediaWiki username",
                    "Enter the username whose password you want to change.",
                    username)
                password = d.get_password(
                    "MediaWiki Password",
                    f"Enter a new password for the MediaWiki '{username}' account.",
                    pass_req=10, min_complexity=3)
                result = reset_password(password, username)
                if result == "success":
                    return
                d.error(
                    f"Unable to change the password:\n{result}\n"
                    "Check the username and try again."
                )

    if configure_password:
        if not password:
            for tries in range(1, 4):
                if 'd' not in locals():
                    d = Dialog('TurnKey Linux - First boot configuration')
                password = d.get_password(
                    "MediaWiki Password",
                    f"Enter a new password for the MediaWiki '{username}' account.",
                    pass_req=10, min_complexity=3)
                try_password = reset_password(password, username)
                if try_password == "success":
                    break
                elif tries == 3:
                    d.error(
                        "Repeated errors setting password. Giving up. Please"
                        " report to TurnKey.",
                    )
                    raise RuntimeError("Unable to set the MediaWiki password")
                d.error(
                    f"Error setting password:\n{try_password}\nPlease try again",
                )
        else:
            try_password = reset_password(password, username)
            if try_password != "success":
                print(f"Unable to set the MediaWiki password: {try_password}", file=sys.stderr)
                sys.exit(1)

    if not configure_address:
        return

    if domain.upper() == 'DEFAULT' and os.environ.get('_TURNKEY_INIT') and sys.stdin.isatty():
        domain = ''

    if not domain:
        if 'd' not in locals():
            d = Dialog('TurnKey Linux - First boot configuration')
        current, _ = wiki_address(inithooks_cache.read('APP_DOMAIN') or '')
        while True:
            value = d.get_input(
                "MediaWiki address",
                "Enter the hostname or IP address people will use to open "
                "MediaWiki. You can change it later in Advanced Menu > Reconfigure.",
                current or '')
            domain, error = wiki_address(value)
            if not error:
                break
            d.error(error)
    else:
        domain, error = wiki_address(domain)
        if error:
            print('Invalid MediaWiki address: ' + error, file=sys.stderr)
            sys.exit(1)

    server = 'https://' + domain
    subprocess.run(['sed', '-i',
            r'\|^\$wgServer|s|=.*|= "%s";|' % server,
            '/var/www/mediawiki/LocalSettings.php'], check=True)
    subprocess.run(['sed', '-i',
            r'\|RewriteRule|s|https://.*|%s/\$1 [R,L]|' % server,
            '/etc/apache2/sites-available/mediawiki.conf'], check=True)
    subprocess.run(["systemctl", "restart", "apache2"], check=True)
    inithooks_cache.write("APP_DOMAIN", domain)


if __name__ == "__main__":
    main()
