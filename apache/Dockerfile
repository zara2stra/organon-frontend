FROM ubuntu:24.04

ENV TZ=Europe/Amsterdam
ENV DEBIAN_FRONTEND=noninteractive
RUN ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone
RUN apt-get update && apt-get install -y apache2 libapache2-mod-auth-mellon && rm -rf /var/lib/apt/lists/*

# Remove the default site and create saml dir
RUN rm /etc/apache2/sites-enabled/*
RUN mkdir /etc/apache2/saml2

# Okta metadata file, uncomment only one!
ADD https://nutanix.okta.com/app/exk1jytbwscKokagz0h8/sso/saml/metadata /etc/apache2/saml2/idp_metadata.xml
#ADD https://dev-6403951.okta.com/app/exk12mhrv6oj9HX0r5d6/sso/saml/metadata /etc/apache2/saml2/idp_metadata.xml

# Enable mods, confs and site.
RUN a2enmod --quiet headers
RUN a2enmod --quiet rewrite
RUN a2enmod --quiet ssl
RUN a2enmod --quiet proxy
RUN a2enmod --quiet proxy_http

# Correct permissions
RUN chown -R www-data:root /etc/apache2/saml2

# Set variables
ENV APACHE_RUN_USER=www-data
ENV APACHE_RUN_GROUP=www-data
ENV APACHE_LOG_DIR=/var/log/apache2
ENV APACHE_LOCK_DIR=/var/lock/apache2
ENV APACHE_PID_FILE=/var/run/apache2.pid

# Start Apache
CMD /usr/sbin/apache2ctl -D FOREGROUND
